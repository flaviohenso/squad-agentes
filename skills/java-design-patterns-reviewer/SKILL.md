---
name: java-design-patterns-reviewer
description: Reviews Java code for adherence to best practices and design patterns as defined in "Head First Design Patterns 2nd Edition". Use when asked to analyze, refactor, or improve Java code quality through the lens of OO design.
---

# Java Design Patterns Reviewer

This skill guides you in reviewing Java code based on the principles and patterns from the "Head First Design Patterns 2nd Edition" book.

## Core Workflow

1. **Analyze the Problem**: Identify what the code is trying to achieve. What varies and what stays the same?
2. **Consult Principles**: Load [references/principles.md](references/principles.md) to check for violations like high coupling or rigid inheritance.
3. **Identify Patterns**: Load [references/patterns.md](references/patterns.md) to see if a specific pattern fits the problem better than the current implementation.
4. **Suggest Improvements**: Provide specific refactoring advice using HFDP terminology (e.g., "Favor composition over inheritance here by using the Strategy pattern").

## Review Criteria

- **Encapsulation**: Are varying behaviors encapsulated (Strategy)?
- **Coupling**: Is the design loosely coupled? Are objects depending on abstractions rather than concrete classes (Dependency Inversion)?
- **Flexibility**: Can new behaviors be added without modifying existing code (OCP)?
- **Creation**: Is object creation decentralized and causing coupling (Factory)?
- **Algorithm structure**: Is there repeated logic that could be unified (Template Method)?

## Output Pattern

When providing a review, structure your response as follows:

1. **Executive Summary**: Brief assessment of the design.
2. **OO Principles Violations**: List any principles being violated.
3. **Pattern Recommendations**: Suggest one or more patterns to solve the issues.
4. **Refactoring Example**: Provide a "Before vs. After" code snippet showing the pattern implementation.
