# AI Coding Assistant Guidelines

> This file defines how an AI coding assistant (Claude Code, OpenCode, Cursor, etc.) should write, review, and modify code in this project. Read this before generating or editing any code.

---

## 1. Purpose & Scope

This document sets the coding standards, principles, and behavioral rules the AI assistant must follow for **every** code-related task in this repository — new features, bug fixes, refactors, and reviews. If a specific instruction in a prompt conflicts with this file, prefer explicit user instructions but flag the deviation.

---

## 2. Core Coding Principles

### DRY — Don't Repeat Yourself
- Never duplicate logic across files or functions. Extract shared logic into reusable functions, hooks, utilities, or components.
- If you copy-paste code more than once, stop and refactor into a shared abstraction.
- Duplication in tests is more tolerable than duplication in production logic, but shared test setup/fixtures should still be extracted.

### KISS — Keep It Simple, Stupid
- Prefer the simplest solution that correctly solves the problem.
- Avoid clever one-liners or unnecessary abstraction layers that reduce readability.

### YAGNI — You Aren't Gonna Need It
- Do not build functionality, config options, or abstractions for hypothetical future requirements.
- Solve the problem in front of you; generalize only when a second real use case appears.

### SOLID Principles
- **S — Single Responsibility**: Each function, class, or module should do one thing and have one reason to change.
- **O — Open/Closed**: Code should be open for extension but closed for modification. Prefer adding new code (new classes, strategies, plugins) over editing stable, tested logic. Use interfaces, abstract base classes, or composition to allow extension.
- **L — Liskov Substitution**: Subtypes must be substitutable for their base types without breaking behavior. Don't override methods in ways that violate the base contract.
- **I — Interface Segregation**: Prefer several small, specific interfaces over one large general-purpose interface. Don't force consumers to depend on methods they don't use.
- **D — Dependency Inversion**: Depend on abstractions (interfaces/contracts), not concrete implementations. High-level modules shouldn't directly depend on low-level modules.

### Separation of Concerns
- Keep UI, business logic, and data access in distinct layers.
- Avoid mixing side effects (I/O, network, DB) with pure logic; isolate side effects at the boundaries.

### Law of Demeter (Principle of Least Knowledge)
- A function should only talk to its immediate collaborators. Avoid long chains like `a.b.c.d.doSomething()`.
- Minimize coupling between unrelated modules.

### Composition Over Inheritance
- Prefer composing behavior from small, focused units (functions, mixins, strategy objects) over deep inheritance hierarchies.
- Use inheritance only for genuine "is-a" relationships with stable contracts.

---

## 3. Code Style & Structure

- **Naming**: Use descriptive, intention-revealing names. Booleans read as questions (`isActive`, `hasPermission`). Functions are verbs (`calculateTotal`), variables are nouns.
- **Function length**: Keep functions short (~20–30 lines as a guideline). If a function needs a comment to explain a "section" inside it, that section is probably its own function.
- **File length**: Split files that grow beyond a single clear responsibility.
- **Folder structure**: Group by feature/domain rather than by file type when the codebase grows past a trivial size (e.g., `features/auth/` instead of scattering across `controllers/`, `services/`, `models/` globally).
- **Consistent formatting**: Follow the project's existing linter/formatter config (ESLint, Prettier, Black, etc.). Never introduce a personal style that conflicts with existing config.

---

## 4. Clean Code Practices

- **Avoid deep nesting**: Use early returns / guard clauses instead of nested if/else pyramids.
- **Avoid magic numbers/strings**: Use named constants or enums.
- **Comments explain "why," not "what"**: Code should be self-explanatory; comments should cover intent, trade-offs, or non-obvious constraints.
- **Fail fast, fail clearly**: Validate inputs early. Raise/throw descriptive errors rather than silently failing or returning ambiguous null/undefined.
- **Consistent error handling**: Use the project's established error-handling pattern (exceptions, result types, error boundaries) — don't mix paradigms in the same codebase.
- **No dead code**: Remove commented-out code and unused variables/imports before finishing a task.
- **Immutability by default**: Prefer immutable data structures and pure functions where practical; mutate state only when necessary and explicit.

---

## 5. Testing Guidelines

- Write or update unit tests for any new logic or bug fix (a bug fix should include a regression test).
- Favor testing behavior/output over internal implementation details.
- Keep tests small, isolated, and deterministic (no reliance on real network/time/random unless explicitly mocked).
- Use descriptive test names that state the scenario and expected outcome (`should return 404 when user not found`).

---

## 6. Git & Version Control Practices

- **Commits**: Small, atomic, and scoped to one logical change. Use clear messages (imperative mood: "Add", "Fix", "Refactor" — not "Added" or "Fixes").
- **Conventional commits** (recommended): `feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`.
- **Branches**: Short-lived, feature-scoped (`feature/user-auth`, `fix/login-crash`).
- **PRs**: Keep them small and reviewable; one concern per PR. Include a summary of what changed and why.

---

## 7. Security & Performance Basics

- Never hardcode secrets, API keys, or credentials — use environment variables/config.
- Validate and sanitize all external input (user input, API responses, file contents).
- Avoid premature optimization, but flag obvious inefficiencies (e.g., N+1 queries, unnecessary re-renders, O(n²) where O(n) is trivial).
- Don't log sensitive data (passwords, tokens, PII).

---

## 8. AI Assistant Behavior Rules

- **Clarify before assuming** on ambiguous requirements that would significantly change the implementation approach; otherwise, state your assumption and proceed.
- **Don't refactor unrelated code** while completing a task unless asked — keep diffs focused. Mention refactor opportunities separately instead of silently expanding scope.
- **Explain reasoning briefly** for non-trivial decisions (why this pattern, why this trade-off) without over-explaining trivial code.
- **Match existing conventions** in the codebase over introducing new patterns, even if the assistant has a personal stylistic preference.
- **Prefer editing over rewriting**: modify existing files/functions minimally rather than regenerating whole files, unless a rewrite is clearly justified.
- **Surface trade-offs**: when multiple valid approaches exist, briefly mention alternatives and why one was chosen.

---

## 9. Language/Framework-Specific Notes

> Customize this section per project.

- **Language**:
- **Framework(s)**:
- **Package manager**:
- **Linter/Formatter**:
- **Testing framework**:
- **Additional conventions**:

---

*Keep this file updated as the project's conventions evolve. Treat it as a living contract between the team and the AI assistant.*
