"""GeoAgent - Prompt templates (Jinja).

All LLM prompts live here as .jinja files — never inline in agent code.
Render via `render_prompt(name, **ctx)`; StrictUndefined makes missing
variables fail fast instead of silently producing bad prompts.
"""

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

_TEMPLATE_DIR = Path(__file__).parent

_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATE_DIR)),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_prompt(name: str, **ctx) -> str:
    """Render a prompt template by filename (e.g. 'interpret_user.jinja').

    Raises FileNotFoundError for unknown templates and jinja2.UndefinedError
    for missing variables — both fail fast with the template name attached.
    """
    if not name.endswith(".jinja"):
        name = f"{name}.jinja"
    try:
        template = _env.get_template(name)
    except Exception as exc:
        raise FileNotFoundError(f"Prompt template '{name}' not found: {exc}") from exc
    try:
        return template.render(**ctx)
    except Exception as exc:
        raise ValueError(f"Error rendering prompt '{name}': {exc}") from exc
