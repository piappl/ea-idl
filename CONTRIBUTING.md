# Contributing to EA-IDL

## Development Setup

```bash
# Sync dependencies, all extras and dev tools (the dev group is installed by default)
uv sync

# Install pre-commit hooks
uv run pre-commit install
```

## Code Quality

### Standards

- **Linter/Formatter**: Ruff (config in `pyproject.toml`)
- **Line length**: 120 chars
- **Python version**: 3.12+ (target: 3.13)
- **Exclusions**: `src/eaidl/templates/` (whitespace-sensitive Jinja2 - do not format)

### Before Committing

```bash
uv run pre-commit run --all-files  # Runs ruff, YAML validation, etc.
uv run pytest                      # Run full test suite
```

## Documentation Standards

### Principles

1. **Be brief** - every word must add value
2. **Avoid repetition** - link instead of duplicating
3. **Code over comments** - write self-explanatory code
4. **Comments only when needed** - explain WHY, not WHAT

### Code Documentation

**Docstrings**: Use only for public APIs and complex algorithms. Keep them short.

```python
# ✅ Good - concise, explains non-obvious behavior
def topological_sort(classes: List[ModelClass]) -> List[ModelClass]:
    """Sort classes by dependencies using Tarjan's SCC algorithm."""
    ...

# ❌ Bad - states the obvious
def get_name(self) -> str:
    """Returns the name of the class."""
    return self.name

# ✅ Better - no docstring needed
def get_name(self) -> str:
    return self.name
```

**Inline comments**: Only for non-obvious logic.

```python
# ✅ Good - explains why
# EA uses 1-based indexing, convert to 0-based
index = ea_index - 1

# ❌ Bad - states the obvious
# Subtract 1 from ea_index
index = ea_index - 1
```

**Type hints**: Always use them - they document better than docstrings.

### Project Documentation

- **README.md** - Quick start, installation, basic usage
- **STRUCTURE.md** - Architecture, data flow, module organization
- **MODEL.md** - EA modeling conventions, stereotypes, naming rules
- **CONTRIBUTING.md** (this file) - Development workflow, standards
- **CLAUDE.md** - AI assistant reference (links only, no duplication)

## Testing

Test database: `tests/data/nafv4.qea`

```bash
# Run all tests
uv run pytest

# Run with coverage
uv run pytest --cov=src/eaidl --cov-report=term-missing

# Run specific test
uv run pytest tests/test_transforms.py::test_flatten_abstract -v
```

**Coverage target**: 85%+

## Web UI Development

The browser UI behind `eaedit serve` is a React app in `web/` (Vite, TypeScript, Biome). The built bundle is committed
in `src/eaedit/ui/static`, so users need no Node.

```bash
npm --prefix web ci          # install the pinned dependencies
npm --prefix web run dev     # Vite dev server; proxies /api to 127.0.0.1:8765 (run `uv run eaedit serve` there)
npm --prefix web run build   # rebuild the bundle into src/eaedit/ui/static
npm --prefix web run lint    # Biome
npm --prefix web run typecheck
npm --prefix web test        # unit tests (Vitest)
npm --prefix web run e2e     # Playwright against tests/data/nafv4.qea, see below
```

- `e2e` starts `uv run eaedit serve` on port 8799 against a temporary copy of the test model, with
  `EAEDIT_UI_TOKEN` and `EAEDIT_UI_REVIEW_TOKEN` set, and stops it afterwards. It runs headless Chromium from `PW_CHROMIUM_PATH` if set, else the
  newest `~/.cache/ms-playwright/chromium-*`; install one with `npx playwright install chromium` if there is none.
- Three pre-commit hooks run when files under `web/` are staged: `web-lint`, `web-typecheck` and `web-bundle`, which
  rebuilds into a temporary directory and fails if it differs from the committed bundle.
- Commit the rebuilt bundle (`src/eaedit/ui/static`) together with the source change that caused it.
- After an API change, regenerate `web/src/api/openapi.json` (`uv run python -m eaedit.ui.openapi > web/src/api/openapi.json`) and run `npm --prefix web run gen:api`.

## Common Tasks

### Adding a Validator

1. Add function to `src/eaidl/validation/{struct,attribute,package}.py`
2. Use `@validator` decorator
3. Configure severity in config YAML: `validators_fail`, `validators_error`, `validators_warn`, or `validators_inform`
4. Add test to `tests/test_validators.py`

**Severity levels:**
- `validators_fail` - Stops generation immediately
- `validators_error` - Logs as ERROR but continues
- `validators_warn` - Logs as WARNING (visible by default)
- `validators_inform` - Logs as INFO (only visible with `--debug`)

```python
from eaidl.validation.base import validator

@validator
def my_validator(config: Configuration, cls: ModelClass):
    if cls.name.startswith("_"):
        raise ValueError("Names cannot start with underscore")
```

**Note**: Decorator wraps function to accept `**kwargs`. In tests, use keyword arguments:

```python
v.struct.my_validator(config, cls=my_class)  # Not: v.struct.my_validator(config, my_class)
```

### Adding a Transformation

1. Add function to `src/eaidl/transforms.py`
2. Call from `generate.py` pipeline
3. Add config option to `config.py` if needed
4. Add test to `tests/test_transforms.py`

### Modifying IDL Templates

Templates in `src/eaidl/templates/idl/` are whitespace-sensitive. Do NOT auto-format.

1. Edit template (careful with whitespace)
2. Test with `uv run pytest tests/test_templates.py tests/test_generate.py`

### Adding CLI Command

1. Add command function to `src/eaidl/cli.py`
2. Use `@setup_command` decorator for common setup (logging, config, version)
3. Update `[project.scripts]` in `pyproject.toml` if needed

## Important Notes

### Template Whitespace

Templates in `src/eaidl/templates/` are excluded from:
- Ruff formatting
- Pre-commit hooks
- Trailing whitespace removal

Do NOT auto-format these files.

## Common Pitfalls

1. **Running tests** - Pre-commit hooks run automatically, but always `uv run pytest` before pushing
2. **Template modifications** - Templates are whitespace-sensitive. Test thoroughly.
3. **Validator severity** - Use `validators_inform` for optional checks (spell check, notes), `validators_warn` for non-critical issues, `validators_fail` only for breaking issues
4. **Abstract class handling** - Test with `tests/test_transforms.py` when modifying inheritance logic
