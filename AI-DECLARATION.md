---
version: "0.1.1"
level: auto
processes:
  design: copilot
  implementation: auto
  testing: assist
  documentation: auto
  review: auto
  deployment: copilot
---

# AI declaration

This format is based on [AI-DECLARATION.md](https://ai-declaration.md/en/0.1.1).

## Notes

- **Requirements are set by a human**: what is built, what is not, and what counts as done.
- **Development is done by AI**: design proposals, code, automated tests and documentation. A human decides on
  the proposals.
- **Testing is led by a human and supported by AI**: the human tries the result and judges it, the AI writes and
  runs the automated checks.
- Not every line was read by a human. A change is merged when its automated checks pass.
- A human decides what is published and is responsible for it.
- The software comes without warranty, as the licence says. Check it yourself before you rely on it.
