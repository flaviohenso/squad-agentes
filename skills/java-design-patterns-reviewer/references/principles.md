# OO Design Principles (Head First Design Patterns)

These principles form the foundation of good object-oriented design and are the "why" behind the patterns.

- **Encapsulate what varies**: Identify the aspects of your application that vary and separate them from what stays the same.
- **Favor composition over inheritance**: Composition (HAS-A) provides more flexibility than inheritance (IS-A) because behaviors can be changed at runtime.
- **Program to interfaces, not implementations**: Coding to a supertype (interface or abstract class) allows the actual implementation to be swapped without affecting the client.
- **Strive for loosely coupled designs**: Objects that interact should have as little knowledge of each other as possible.
- **Open-Closed Principle (OCP)**: Classes should be open for extension but closed for modification.
- **Dependency Inversion Principle**: Depend on abstractions. Do not depend on concrete classes. (High-level components should not depend on low-level components; both should depend on abstractions).
- **Principle of Least Knowledge (Law of Demeter)**: Talk only to your immediate friends. Avoid long chains of method calls (e.g., `a.getB().getC().doSomething()`).
- **Hollywood Principle**: Don't call us, we'll call you. Let high-level components decide when and how to call low-level components (e.g., Template Method).
- **Single Responsibility Principle (SRP)**: A class should have only one reason to change.
