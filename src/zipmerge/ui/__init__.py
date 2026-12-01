"""Qt Widgets UI and lazily loaded public components."""

from importlib import import_module


_EXPORTS = {
    "export_bar": ("ExportBar",),
    "export_runner": ("ConflictDialog", "ExportWorker", "ProgressDialog", "prepare_options", "run_export_dialog"),
    "extraction_runner": ("ExtractionProgressDialog", "ExtractionResult", "ExtractionWorker", "run_extraction_dialog"),
    "main_window": ("LAYOUT_BOTTOM", "LAYOUT_COLUMNS", "MainWindow", "WorkspaceTab"),
    "preview_panel": ("PreviewPanel",),
    "settings_dialog": ("SettingsDialog",),
    "source_panel": ("SourcePanel",),
    "target_panel": ("TargetPanel",),
    "temporary_archive": ("TemporaryArchiveCard",),
    "video_preview": ("VideoPreview",),
}
_MODULE_FOR_EXPORT = {name: module for module, names in _EXPORTS.items() for name in names}
__all__ = list(_MODULE_FOR_EXPORT)


def __getattr__(name: str):
    module = _MODULE_FOR_EXPORT.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value
