# Documentation

| Page | What it covers |
|---|---|
| [demo.md](demo.md) | **Start here.** Evaluating this in ten minutes, no installs |
| [../ARCHITECTURE.md](../ARCHITECTURE.md) | Why the system is shaped this way |
| [decisions.md](decisions.md) | Every design call, and the alternative rejected |
| [controls.md](controls.md) | The control catalogue *(generated)* |
| [policy.md](policy.md) | Thresholds and what each one means *(generated)* |
| [data-model.md](data-model.md) | Event model and database schema *(generated)* |
| [security.md](security.md) | What is defended, and what is not |
| [roadmap.md](roadmap.md) | v0.1 to v1.0, and what would reorder it |

Pages marked *(generated)* are rendered from the code:

```bash
python -m controlai.cli docs
```

A test fails if the committed files have drifted from what the code produces, so
stale documentation is a failing build rather than a discovery six months later.
