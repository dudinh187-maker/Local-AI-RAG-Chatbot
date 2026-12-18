from __future__ import annotations

from importlib import import_module

__all__ = [
    "ContextManager",
    "CustomerContext",
    "TopicState",
    "DialogueAction",
    "DialogueDecision",
    "DialogueManager",
    "ResponseGenerator",
    "ModelResolution",
    "GenerationOutput",
    "ModelUnavailableError",
    "resolve_generation_model",
    "build_system_prompt",
    "generate_contextual_response",
    "ResponseValidator",
    "ValidationResult",
    "validate_response",
]

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "ContextManager": ("backend.core.context_manager", "ContextManager"),
    "CustomerContext": ("backend.core.context_manager", "CustomerContext"),
    "TopicState": ("backend.core.context_manager", "TopicState"),
    "DialogueAction": ("backend.core.dialogue_manager", "DialogueAction"),
    "DialogueDecision": ("backend.core.dialogue_manager", "DialogueDecision"),
    "DialogueManager": ("backend.core.dialogue_manager", "DialogueManager"),
    "ResponseGenerator": ("backend.core.response_generator", "ResponseGenerator"),
    "ModelResolution": ("backend.core.response_generator", "ModelResolution"),
    "GenerationOutput": ("backend.core.response_generator", "GenerationOutput"),
    "ModelUnavailableError": ("backend.core.response_generator", "ModelUnavailableError"),
    "resolve_generation_model": ("backend.core.response_generator", "resolve_generation_model"),
    "build_system_prompt": ("backend.core.response_generator", "build_system_prompt"),
    "generate_contextual_response": ("backend.core.response_generator", "generate_contextual_response"),
    "ResponseValidator": ("backend.core.response_validator", "ResponseValidator"),
    "ValidationResult": ("backend.core.response_validator", "ValidationResult"),
    "validate_response": ("backend.core.response_validator", "validate_response"),
}


def __getattr__(name: str):
    if name in _LAZY_EXPORTS:
        module_path, attr_name = _LAZY_EXPORTS[name]
        mod = import_module(module_path)
        return getattr(mod, attr_name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
