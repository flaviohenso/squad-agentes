"""Gerenciador de Git Flow e Trunk-Based Development para a Squad.

Regras fundamentais:
1. Opera exclusivamente sobre o repositório alvo se ele possuir seu próprio `.git` (nunca afeta repositórios pais).
2. Se a branch `develop` já existir no repositório (local ou `origin/develop`), utiliza **Git Flow** automaticamente sem perguntar ao humano.
3. Somente se a branch `develop` NÃO existir (e não houver estratégia já salva em `.squad/git_strategy.json`), pergunta ao humano (`approver.ask_git_strategy`) se o projeto usa **Git Flow** ou **Trunk-Based**:
   - Se `gitflow`: cria a branch `develop` a partir da branch principal (`main`/`master`) e ramifica a demanda a partir de `develop`.
   - Se `trunk-based`: NÃO cria a branch `develop` e ramifica a demanda diretamente da branch principal (`main`/`master`).
4. Cada tarefa do `DevAgent` que passa no build/testes gera um commit atômico (Conventional Commits) contendo apenas os arquivos da tarefa.
5. Após o aceite final do PO (`po-acceptor`), NÃO realiza merge automático: faz push da branch (se houver `origin`), cria o Pull Request (ou gera a URL de criação/comparação do PR + manifesto `PULL_REQUEST.md`) e disponibiliza a URL do PR para revisão humana.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import unicodedata
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from squad.core.approval import Approver
from squad.core.security import sanitize_remote_url, validate_demand_key
from squad.models import (
    Demand,
    DevOutput,
    FileChange,
    POAcceptance,
    QAReport,
    RefinedStory,
    TechDesign,
)


class GitBranchInfo(BaseModel):
    enabled: bool = True
    strategy: Literal["gitflow", "trunk-based", "none"] = "gitflow"
    main_branch: str = "main"
    base_branch: str = "develop"
    branch_name: str = ""
    commits: list[str] = []
    pr_url: str = ""
    pr_file: str = ""


def slugify_branch_part(text: str, max_len: int = 40) -> str:
    """Converte um título em slug ASCII seguro para nome de branch Git."""
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    return slug or "demanda"


def format_conventional_commit(demand_key: str, task_id: str, summary: str, raw_message: str = "") -> str:
    """Garante que a mensagem de commit siga Conventional Commits e referencie a demanda e tarefa."""
    msg = raw_message.strip()
    if msg and re.match(r"^(feat|fix|refactor|test|chore|docs|perf)(\([^)]+\))?:\s+", msg):
        return msg
    commit_type = "fix" if task_id.upper().startswith("BUGFIX") else "feat"
    clean_summary = (msg or summary).strip().rstrip(".")
    return f"{commit_type}({demand_key}): [{task_id}] {clean_summary}"


def ensure_squad_gitignore(repo: Path) -> Path:
    """Cria/atualiza `<repo>/.squad/.gitignore` para ignorar artefatos operacionais da Squad no Git da API."""
    squad_dir = repo / ".squad"
    squad_dir.mkdir(parents=True, exist_ok=True)
    gi = squad_dir / ".gitignore"
    if not gi.exists() or gi.read_text(encoding="utf-8").strip() != "*":
        gi.write_text("*\n", encoding="utf-8")
    return gi


class GitFlowManager:
    """Gerencia branches, commits atômicos por tarefa e abertura de Pull Request no repositório alvo."""

    def __init__(self, repo: str | Path, init_if_missing: bool = True):
        self.repo = Path(repo).resolve()
        self.init_if_missing = init_if_missing
        self._lock = threading.RLock()

    def is_git_repo(self) -> bool:
        """Retorna True se o repositório da API possuir `.git` próprio."""
        return (self.repo / ".git").exists()

    def _run_git(
        self,
        args: list[str],
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        import os

        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GCM_INTERACTIVE"] = "never"
        return subprocess.run(
            ["git", *args],
            cwd=str(self.repo),
            env=env,
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=check,
        )

    def ensure_repo(self) -> bool:
        """Garante que o repositório da API possui controle Git próprio (`.git`) e commit inicial."""
        ensure_squad_gitignore(self.repo)
        if self.is_git_repo():
            self._ensure_git_identity()
            head_check = self._run_git(["rev-parse", "--verify", "HEAD"], check=False)
            if head_check.returncode != 0:
                self._run_git(["add", "-A"], check=False)
                self._run_git(["commit", "--allow-empty", "-m", "chore: initial commit"], check=False)
            return True
        if not self.init_if_missing:
            return False

        self._run_git(["init", "-b", "main"], check=False)
        if not self.is_git_repo():
            self._run_git(["init"], check=True)
        self._ensure_git_identity()

        head_check = self._run_git(["rev-parse", "--verify", "HEAD"], check=False)
        if head_check.returncode != 0:
            self._run_git(["add", "-A"], check=False)
            self._run_git(["commit", "--allow-empty", "-m", "chore: initial commit"], check=False)
        return True

    def _ensure_git_identity(self) -> None:
        name_res = self._run_git(["config", "user.name"], check=False)
        if not name_res.stdout.strip():
            self._run_git(["config", "user.name", "Squad AI Dev"], check=False)
        email_res = self._run_git(["config", "user.email"], check=False)
        if not email_res.stdout.strip():
            self._run_git(["config", "user.email", "squad-dev@local"], check=False)

    def branch_exists(self, branch: str) -> bool:
        res = self._run_git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], check=False)
        return res.returncode == 0

    def remote_branch_exists(self, branch: str, remote: str = "origin") -> bool:
        res = self._run_git(["show-ref", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}"], check=False)
        return res.returncode == 0

    def current_branch(self) -> str:
        res = self._run_git(["rev-parse", "--abbrev-ref", "HEAD"], check=False)
        return res.stdout.strip() if res.returncode == 0 else ""

    def detect_main_branch(self) -> str:
        for candidate in ("main", "master"):
            if self.branch_exists(candidate):
                return candidate
        for candidate in ("main", "master"):
            if self.remote_branch_exists(candidate):
                self._run_git(["branch", candidate, f"origin/{candidate}"], check=False)
                return candidate
        curr = self.current_branch()
        return curr if curr and curr != "HEAD" else "main"

    def resolve_branching_strategy(
        self,
        approver: Approver,
    ) -> tuple[Literal["gitflow", "trunk-based"], str, str]:
        """Resolve a estratégia de branches (`gitflow` vs `trunk-based`) e garante a branch base.

        Regra estrita:
        - Se `develop` já existir (local ou em `origin/develop`), usa `gitflow` sem perguntar ao humano.
        - Se `develop` NÃO existir:
          - Verifica se já há decisão salva em `.squad/git_strategy.json`.
          - Caso contrário, pergunta ao humano via `approver.ask_git_strategy(repo.name, main_branch)` e aguarda resposta.
          - Se a resposta for `trunk-based`, NÃO cria a branch `develop` e usa `main`/`master` como base.
          - Se a resposta for `gitflow`, cria a branch `develop` a partir de `main`/`master`.
        """
        main_branch = self.detect_main_branch()
        strategy_file = self.repo / ".squad" / "git_strategy.json"
        has_origin = bool(self.get_remote_url("origin"))
        if has_origin and self.branch_exists(main_branch) and not self.remote_branch_exists(main_branch):
            self._run_git(["push", "-u", "origin", main_branch], check=False)

        # 1. Verifica se `develop` já existe localmente ou no remoto
        if self.branch_exists("develop"):
            if has_origin and not self.remote_branch_exists("develop"):
                self._run_git(["push", "-u", "origin", "develop"], check=False)
            return "gitflow", main_branch, "develop"
        if self.remote_branch_exists("develop"):
            self._run_git(["branch", "develop", "origin/develop"], check=False)
            return "gitflow", main_branch, "develop"

        # 2. `develop` NÃO existe -> verifica se o humano já respondeu antes para este repositório
        chosen_strategy: Literal["gitflow", "trunk-based"] | None = None
        if strategy_file.is_file():
            try:
                saved = json.loads(strategy_file.read_text(encoding="utf-8"))
                if saved.get("strategy") in ("gitflow", "trunk-based"):
                    chosen_strategy = saved["strategy"]
            except Exception:
                chosen_strategy = None

        # 3. Pergunta ao humano se ainda não houver decisão
        if chosen_strategy is None:
            chosen_strategy = approver.ask_git_strategy(self.repo.name, main_branch=main_branch)
            strategy_file.parent.mkdir(parents=True, exist_ok=True)
            strategy_file.write_text(
                json.dumps(
                    {
                        "strategy": chosen_strategy,
                        "main_branch": main_branch,
                        "base_branch": "develop" if chosen_strategy == "gitflow" else main_branch,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

        if chosen_strategy == "gitflow":
            if not self.branch_exists("develop"):
                self._run_git(["branch", "develop", main_branch], check=False)
            if self.get_remote_url("origin") and not self.remote_branch_exists("develop"):
                self._run_git(["push", "-u", "origin", "develop"], check=False)
            return "gitflow", main_branch, "develop"

        # Trunk-Based: NÃO cria `develop`, usa `main_branch` diretamente
        return "trunk-based", main_branch, main_branch

    def compute_demand_branch_name(self, demand: Demand) -> tuple[str, bool]:
        """Retorna `(branch_name, is_hotfix)` de acordo com o tipo e prioridade da demanda."""
        safe_key = validate_demand_key(demand.key)
        issue_type = (demand.issue_type or "Story").strip().lower()
        priority = (demand.priority or "Medium").strip().lower()
        slug = slugify_branch_part(demand.title)

        if issue_type == "hotfix" or (issue_type in ("bug", "bugfix", "defect") and priority in ("highest", "critical", "blocker")):
            return f"hotfix/{safe_key}-{slug}", True
        if issue_type in ("bug", "bugfix", "defect"):
            return f"bugfix/{safe_key}-{slug}", False
        return f"feature/{safe_key}-{slug}", False

    def prepare_demand_branch(self, demand: Demand, approver: Approver) -> GitBranchInfo:
        """Resolve a estratégia, posiciona o repositório na branch da demanda e retorna `GitBranchInfo`."""
        if not self.ensure_repo():
            return GitBranchInfo(enabled=False, strategy="none")

        strategy, main_branch, default_base = self.resolve_branching_strategy(approver)
        branch_name, is_hotfix = self.compute_demand_branch_name(demand)
        base_branch = main_branch if is_hotfix else default_base

        if self.get_remote_url("origin"):
            self._run_git(["fetch", "origin", "--prune"], check=False)
            for b in {main_branch, base_branch}:
                if self.remote_branch_exists(b):
                    if self.current_branch() == b:
                        self._run_git(["merge", "--ff-only", f"origin/{b}"], check=False)
                    elif self.branch_exists(b):
                        is_anc = self._run_git(["merge-base", "--is-ancestor", b, f"origin/{b}"], check=False)
                        if is_anc.returncode == 0:
                            self._run_git(["branch", "-f", b, f"origin/{b}"], check=False)

        curr = self.current_branch()
        if curr != branch_name:
            if self.branch_exists(branch_name):
                self._run_git(["checkout", branch_name], check=False)
            else:
                self._run_git(["checkout", "-b", branch_name, base_branch], check=False)

        return GitBranchInfo(
            enabled=True,
            strategy=strategy,
            main_branch=main_branch,
            base_branch=base_branch,
            branch_name=branch_name,
        )

    def commit_task_changes(
        self,
        demand_key: str,
        task_id: str,
        task_title: str,
        changes: list[FileChange],
        raw_commit_message: str = "",
        branch_name: str = "",
    ) -> tuple[str, str]:
        """Faz stage apenas dos arquivos alterados pela tarefa e cria um commit atômico.

        Retorna `(commit_message, commit_hash)`.
        """
        commit_msg = format_conventional_commit(demand_key, task_id, task_title, raw_commit_message)
        if not self.is_git_repo():
            return commit_msg, ""

        self._ensure_git_identity()
        if branch_name and self.current_branch() != branch_name:
            if self.branch_exists(branch_name):
                self._run_git(["checkout", branch_name], check=False)
            else:
                self._run_git(["checkout", "-b", branch_name], check=False)

        for ch in changes:
            rel = ch.path.lstrip("./")
            if ch.action == "delete":
                self._run_git(["rm", "-f", "--ignore-unmatch", "--", rel], check=False)
            else:
                self._run_git(["add", "--", rel], check=False)

        # Verifica se há alterações no stage para commitar
        diff_cached = self._run_git(["diff", "--cached", "--quiet"], check=False)
        if diff_cached.returncode != 0:
            self._run_git(["commit", "-m", commit_msg], check=False)

        rev = self._run_git(["rev-parse", "--short", "HEAD"], check=False)
        commit_hash = rev.stdout.strip() if rev.returncode == 0 else ""
        return commit_msg, commit_hash

    @staticmethod
    def compute_task_branch_name(demand_key: str, task_id: str) -> str:
        """Retorna o nome da branch isolada da tarefa baseada na demanda (ex.: task/CLI-28/t1)."""
        safe_key = validate_demand_key(demand_key)
        return f"task/{safe_key}/{slugify_branch_part(task_id, max_len=30)}"

    def worktree_path_for(self, demand_key: str, task_id: str) -> Path:
        safe_key = validate_demand_key(demand_key)
        return self.repo / ".squad" / "worktrees" / safe_key / slugify_branch_part(task_id, max_len=30)

    def _remove_worktree_unlocked(self, wt_path: Path) -> None:
        if wt_path.exists():
            self._run_git(["worktree", "remove", "--force", str(wt_path)], check=False)
            if wt_path.exists():
                shutil.rmtree(wt_path, ignore_errors=True)
        if wt_path.parent.exists() and not any(wt_path.parent.iterdir()):
            wt_path.parent.rmdir()
        self._run_git(["worktree", "prune"], check=False)

    def create_task_worktree(self, demand_key: str, task_id: str, demand_branch: str) -> tuple[Path, str]:
        """Cria uma git worktree e branch da tarefa baseadas na branch principal da demanda."""
        task_branch = self.compute_task_branch_name(demand_key, task_id)
        wt_path = self.worktree_path_for(demand_key, task_id)
        with self._lock:
            ensure_squad_gitignore(self.repo)
            self._remove_worktree_unlocked(wt_path)
            wt_path.parent.mkdir(parents=True, exist_ok=True)
            if self.is_git_repo():
                base_ref = demand_branch if (demand_branch and self.branch_exists(demand_branch)) else "HEAD"
                res = self._run_git(
                    ["worktree", "add", "-B", task_branch, str(wt_path), base_ref],
                    check=False,
                )
                if res.returncode != 0:
                    raise RuntimeError(f"Falha ao criar worktree '{wt_path}' para '{task_branch}': {res.stderr or res.stdout}")
            else:
                shutil.copytree(self.repo, wt_path, ignore=shutil.ignore_patterns("target", ".squad", ".git"))
        return wt_path, task_branch

    def merge_task_branch(
        self,
        demand_branch: str,
        task_branch: str,
        demand_key: str,
        task_id: str,
        delete_task_branch: bool = True,
    ) -> tuple[bool, str]:
        """Faz merge da branch da tarefa para a branch principal da demanda e remove a worktree/branch da tarefa."""
        wt_path = self.worktree_path_for(demand_key, task_id)
        with self._lock:
            if not self.is_git_repo():
                self._remove_worktree_unlocked(wt_path)
                return True, ""
            self._ensure_git_identity()
            if demand_branch and self.current_branch() != demand_branch:
                co = self._run_git(["checkout", demand_branch], check=False)
                if co.returncode != 0:
                    self._remove_worktree_unlocked(wt_path)
                    return False, (co.stderr or co.stdout).strip()

            merge_msg = f"merge({demand_key}): integrar [{task_id}] em {demand_branch}"
            res = self._run_git(["merge", "--no-ff", "--no-edit", task_branch, "-m", merge_msg], check=False)
            self._remove_worktree_unlocked(wt_path)

            if res.returncode != 0:
                conflict_detail = (res.stderr or res.stdout).strip()
                self._run_git(["merge", "--abort"], check=False)
                if delete_task_branch and self.branch_exists(task_branch):
                    self._run_git(["branch", "-D", task_branch], check=False)
                return False, conflict_detail

            if delete_task_branch and self.branch_exists(task_branch):
                del_res = self._run_git(["branch", "-d", task_branch], check=False)
                if del_res.returncode != 0:
                    self._run_git(["branch", "-D", task_branch], check=False)

            rev = self._run_git(["rev-parse", "--short", "HEAD"], check=False)
            return True, (rev.stdout.strip() if rev.returncode == 0 else "")

    def cleanup_task_worktree(self, demand_key: str, task_id: str, delete_branch: bool = True) -> None:
        """Remove worktree (e opcionalmente a branch) de uma tarefa sem mergear."""
        wt_path = self.worktree_path_for(demand_key, task_id)
        task_branch = self.compute_task_branch_name(demand_key, task_id)
        with self._lock:
            if self.is_git_repo():
                self._remove_worktree_unlocked(wt_path)
                if delete_branch and self.branch_exists(task_branch):
                    self._run_git(["branch", "-D", task_branch], check=False)
            elif wt_path.exists():
                shutil.rmtree(wt_path, ignore_errors=True)

    def cleanup_demand_worktrees(self, demand_key: str, delete_branches: bool = True) -> None:
        """Remove todas as worktrees e branches temporárias `task/<demand_key>/*`."""
        safe_key = validate_demand_key(demand_key)
        wt_root = self.repo / ".squad" / "worktrees" / safe_key
        with self._lock:
            if wt_root.exists():
                for child in list(wt_root.iterdir()):
                    if self.is_git_repo():
                        self._remove_worktree_unlocked(child)
                    else:
                        shutil.rmtree(child, ignore_errors=True)
                shutil.rmtree(wt_root, ignore_errors=True)
            if self.is_git_repo():
                self._run_git(["worktree", "prune"], check=False)
                if delete_branches:
                    refs = self._run_git(["for-each-ref", "--format=%(refname:short)", f"refs/heads/task/{demand_key}/"], check=False)
                    for b in (refs.stdout or "").splitlines():
                        b = b.strip()
                        if b:
                            self._run_git(["branch", "-D", b], check=False)

    def reset_demand_branch(self, demand_key: str, demand_branch: str, base_branch: str) -> None:
        """Limpa worktrees/branches de tarefa e reinicia a branch principal da demanda a partir da base (develop/main)."""
        with self._lock:
            self.cleanup_demand_worktrees(demand_key, delete_branches=True)
            if not self.is_git_repo() or not demand_branch:
                return
            target_base = base_branch if (base_branch and self.branch_exists(base_branch)) else self.detect_main_branch()
            self._run_git(["checkout", "-B", demand_branch, target_base], check=False)

    def is_commit_in_current_branch(self, commit_hash: str) -> bool:
        """Verifica se `commit_hash` existe e é ancestral do HEAD atual."""
        if not commit_hash or not self.is_git_repo():
            return False
        res = self._run_git(["merge-base", "--is-ancestor", commit_hash, "HEAD"], check=False)
        return res.returncode == 0

    def ensure_task_committed(
        self,
        demand_key: str,
        task_id: str,
        task_title: str,
        dev_output: DevOutput,
        branch_name: str = "",
    ) -> bool:
        """Garante que uma tarefa retomada do checkpoint está aplicada e commitada na branch da demanda."""
        if not self.is_git_repo():
            return False
        from squad.core.sandbox import apply_changes

        if branch_name and self.current_branch() != branch_name:
            if self.branch_exists(branch_name):
                self._run_git(["checkout", branch_name], check=False)

        in_history = self.is_commit_in_current_branch(dev_output.commit_hash)
        rel_paths = [ch.path.lstrip("./") for ch in dev_output.changes]
        dirty = False
        if rel_paths:
            status_res = self._run_git(["status", "--porcelain", "--", *rel_paths], check=False)
            dirty = bool(status_res.stdout.strip())

        if in_history and not dirty:
            return False

        apply_changes(self.repo, dev_output.changes)
        commit_msg, commit_hash = self.commit_task_changes(
            demand_key=demand_key,
            task_id=task_id,
            task_title=task_title,
            changes=dev_output.changes,
            raw_commit_message=dev_output.commit_message,
            branch_name=branch_name,
        )
        dev_output.commit_message = commit_msg
        dev_output.commit_hash = commit_hash
        if branch_name:
            dev_output.branch_name = branch_name
        return True

    def get_remote_url(self, remote: str = "origin") -> str:
        if not self.is_git_repo():
            return ""
        res = self._run_git(["remote", "get-url", remote], check=False)
        return res.stdout.strip() if res.returncode == 0 else ""

    @staticmethod
    def build_compare_pr_url(remote_url: str, base_branch: str, head_branch: str, repo_name: str = "repo") -> str:
        """Constrói a URL de abertura de Pull Request (GitHub, GitLab, Bitbucket, Azure DevOps) sem expor credenciais."""
        clean = sanitize_remote_url(remote_url.strip())
        if clean.endswith(".git"):
            clean = clean[:-4]

        # SSH: git@github.com:owner/repo
        ssh_match = re.match(r"^git@([^:]+):(.+)$", clean)
        if ssh_match:
            host, path = ssh_match.group(1), ssh_match.group(2).strip("/")
            clean = f"https://{host}/{path}"

        if clean.startswith("http://") or clean.startswith("https://"):
            if "gitlab" in clean:
                return (
                    f"{clean}/-/merge_requests/new?"
                    f"merge_request[source_branch]={head_branch}&merge_request[target_branch]={base_branch}"
                )
            if "bitbucket.org" in clean:
                return f"{clean}/pull-requests/new?source={head_branch}&dest={base_branch}"
            if "dev.azure.com" in clean or "visualstudio.com" in clean:
                return f"{clean}/pullrequestcreate?sourceRef={head_branch}&targetRef={base_branch}"
            return f"{clean}/compare/{base_branch}...{head_branch}?expand=1"

        return f"https://github.com/local/{repo_name}/compare/{base_branch}...{head_branch}?expand=1"

    def create_pull_request(
        self,
        demand: Demand,
        story: RefinedStory,
        design: TechDesign,
        dev_outputs: list[DevOutput],
        qa_report: QAReport,
        acceptance: POAcceptance,
        branch_info: GitBranchInfo,
    ) -> tuple[str, Path]:
        """Prepara o Pull Request após o aceite do PO SEM realizar merge automático.

        1. Gera o documento `<repo>/.squad/demands/<KEY>/PULL_REQUEST.md` com o corpo completo do PR.
        2. Se o repositório tiver remote `origin`, faz `git push -u origin <branch_name>` e tenta criar o PR
           via GitHub CLI (`gh pr create`) caso disponível e autenticado.
        3. Caso `gh` não esteja autenticado/disponível, disponibiliza a URL direta de criação/revisão do PR
           no provedor Git (`https://github.com/<owner>/<repo>/compare/<base>...<head>?expand=1`).
        """
        out_dir = self.repo / ".squad" / "demands" / demand.key
        out_dir.mkdir(parents=True, exist_ok=True)
        pr_file = out_dir / "PULL_REQUEST.md"

        head_branch = branch_info.branch_name or f"feature/{demand.key}-{slugify_branch_part(demand.title)}"
        base_branch = branch_info.base_branch or "develop"
        pr_title = f"[{demand.key}] {demand.title}"

        commits_lines = [
            f"- `{o.commit_hash or 'HEAD'}` — **{o.task_id}**: `{o.commit_message or o.summary}` ({len(o.changes)} arquivo(s))"
            for o in dev_outputs
        ]
        ac_lines = [
            f"- [{'x' if c.met else ' '}] **{c.criterion_id}**: {c.evidence}"
            for c in acceptance.criteria_evaluation
        ]
        sc_passed = sum(1 for s in qa_report.scenario_results if s.status == "passed")

        pr_body = "\n".join(
            [
                f"# Pull Request — `{demand.key}`: {demand.title}",
                "",
                f"- **Estratégia Git:** `{branch_info.strategy}`",
                f"- **Branch de Origem (Head):** `{head_branch}`",
                f"- **Branch de Destino (Base):** `{base_branch}`",
                f"- **Status de Qualidade (QA):** `{qa_report.verdict.upper()}` ({sc_passed}/{len(qa_report.scenario_results)} cenários aprovados)",
                f"- **Aceite do Product Owner:** `{acceptance.decision.upper()}`",
                "",
                "## 1. Resumo de Negócio",
                story.summary,
                "",
                f"**Objetivo:** {story.business_goal}",
                "",
                "## 2. Abordagem Arquitetural (Tech Lead)",
                design.approach,
                "",
                "## 3. Commits e Tarefas Implementadas",
                *(commits_lines or ["- Nenhuma tarefa registrada."]),
                "",
                "## 4. Critérios de Aceite Homologados pelo PO",
                *ac_lines,
                "",
                "## 5. Release Notes",
                acceptance.release_notes or story.summary,
                "",
            ]
        )
        pr_file.write_text(pr_body, encoding="utf-8")

        remote_url = self.get_remote_url("origin")
        pr_url = self.build_compare_pr_url(remote_url, base_branch, head_branch, repo_name=self.repo.name)

        if self.is_git_repo() and remote_url:
            main_branch = branch_info.main_branch or self.detect_main_branch()
            if self.branch_exists(main_branch) and not self.remote_branch_exists(main_branch):
                self._run_git(["push", "-u", "origin", main_branch], check=False)
            if self.branch_exists(base_branch) and not self.remote_branch_exists(base_branch):
                self._run_git(["push", "-u", "origin", base_branch], check=False)
            push_res = self._run_git(["push", "-u", "origin", head_branch], check=False)
            if push_res.returncode == 0 and shutil.which("gh"):
                gh_res = subprocess.run(
                    [
                        "gh",
                        "pr",
                        "create",
                        "--base",
                        base_branch,
                        "--head",
                        head_branch,
                        "--title",
                        pr_title,
                        "--body-file",
                        str(pr_file),
                    ],
                    cwd=str(self.repo),
                    text=True,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                if gh_res.returncode == 0:
                    for line in gh_res.stdout.splitlines():
                        if line.strip().startswith("http://") or line.strip().startswith("https://"):
                            pr_url = line.strip()
                            break

        branch_info.pr_url = pr_url
        branch_info.pr_file = str(pr_file)
        return pr_url, pr_file
