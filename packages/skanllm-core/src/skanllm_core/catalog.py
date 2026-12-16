"""One model catalog for the CLI model commands and the desktop model manager.

OCR engines and editor models know how to report, install and remove themselves;
this module only merges their entries into rows and resolves user-facing model
names (short keys, aliases or full references) to the right adapter.
"""

from __future__ import annotations

from . import editors, engines, server


def _ramalama_rows() -> dict:
    return server.list_models()


def catalog_entries(installed_models: dict | None = None) -> list[dict]:
    if installed_models is None:
        installed_models = _ramalama_rows()
    rows: list[dict] = []
    for engine in engines.all():
        if not engine.catalog:
            continue
        state = engine.status(installed_models)
        rows.append(
            {
                "kind": "engine",
                "role": "ocr",
                "key": engine.key,
                "label": engine.catalog_label or engine.label,
                "reference": engine.reference,
                "size": state.get("size", "—"),
                "installed": bool(state.get("installed")),
                "license_required": engine.license_required,
                "license_title": engine.license_title,
                "license_text": engine.license_text,
            }
        )
    for model in editors.EDITOR_MODELS.values():
        state = model.status(installed_models)
        rows.append(
            {
                "kind": "editor",
                "role": "editor",
                "key": model.key,
                "label": model.label,
                "reference": model.reference,
                "size": state.get("size", "—"),
                "installed": bool(state.get("installed")),
                "license_required": False,
                "license_title": "",
                "license_text": "",
            }
        )
    return rows


def resolve_model(name: str):
    for engine in engines.all():
        if not engine.manageable:
            continue
        if name in {engine.key, engine.reference, *engine.aliases}:
            return engine
    for model in editors.EDITOR_MODELS.values():
        if name in {model.key, model.reference}:
            return model
    return None


def install_model(name: str, progress=None, *, accept_license: bool = False) -> None:
    target = resolve_model(name)
    if target is None:
        if "://" in name:
            server.pull_model(name, progress)
            return
        raise RuntimeError(f"Nieznany model: {name}")
    if getattr(target, "license_required", False) and not accept_license:
        raise RuntimeError(target.install_license_message)
    target.install(progress)


def remove_model(name: str) -> None:
    target = resolve_model(name)
    if target is None:
        if "://" in name:
            server.remove_model(name)
            return
        raise RuntimeError(f"Nieznany model: {name}")
    target.remove()
