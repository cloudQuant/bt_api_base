"""
Dependency injection container for modern bt_api_py architecture.
"""

from __future__ import annotations

import inspect
import threading
import typing
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any, ParamSpec, TypeVar, cast

T = TypeVar("T")
P = ParamSpec("P")

__all__ = [
    "DIContainer",
    "Container",
    "injectable",
    "singleton",
    "scoped",
    "inject",
    "inject_method",
    "Deferred",
    "is_deferred",
]


class DIContainer:
    """Dependency injection container with lifetime management."""

    def __init__(self) -> None:
        """__init__ method"""
        self._services: dict[type, Any] = {}
        self._factories: dict[type, Callable[[], Any]] = {}
        self._singletons: dict[type, Any] = {}
        self._scoped_services: dict[type, Callable[[], Any]] = {}
        self._lock = threading.RLock()
        # QA-05: the active scope lives per execution context (asyncio task or
        # thread), not on the shared container, so overlapping tasks/threads
        # never see each other's scoped instances.
        self._scope_var: ContextVar[dict[type, Any] | None] = ContextVar(
            "bt_api_base_di_scope", default=None
        )
        self._resolving_local = threading.local()

    @property
    def _current_scope(self) -> dict[type, Any] | None:
        """Active scope of the *current* context (compatibility accessor)."""

        return self._scope_var.get()

    def register_singleton(self, interface: type[T], implementation: type[T]) -> DIContainer:
        """Register a singleton service."""
        with self._lock:
            self._clear_registration(interface)
            self._services[interface] = implementation
            return self

    def register_transient(self, interface: type[T], implementation: type[T]) -> DIContainer:
        """Register a transient service (new instance each time)."""
        with self._lock:
            self._clear_registration(interface)
            self._factories[interface] = implementation
            return self

    def register_scoped(self, interface: type[T], implementation: type[T]) -> DIContainer:
        """Register a scoped service (one instance per scope)."""
        with self._lock:
            self._clear_registration(interface)
            self._scoped_services[interface] = implementation
            return self

    def register_instance(self, interface: type[T], instance: T) -> DIContainer:
        """Register a specific instance."""
        with self._lock:
            self._clear_registration(interface)
            self._singletons[interface] = instance
            return self

    def _get_resolving_stack(self) -> list[type[Any]]:
        stack = getattr(self._resolving_local, "stack", None)
        if stack is None:
            stack = []
            self._resolving_local.stack = stack
        return cast("list[type[Any]]", stack)

    def resolve(self, interface: type[T]) -> T:
        """Resolve a service instance."""
        with self._lock:
            # Check if we have a pre-registered singleton
            if interface in self._singletons:
                return cast("T", self._singletons[interface])

            # Check scoped services
            if interface in self._scoped_services:
                if self._current_scope is not None and interface in self._current_scope:
                    return cast("T", self._current_scope[interface])

            resolving = self._get_resolving_stack()
            if interface in resolving:
                chain = " -> ".join(
                    getattr(item, "__name__", repr(item)) for item in [*resolving, interface]
                )
                raise ValueError(f"Circular dependency detected: {chain}")

            if interface in self._scoped_services:
                implementation = self._scoped_services[interface]
                resolving.append(interface)
                try:
                    instance = self._create_instance(implementation)
                finally:
                    resolving.pop()
                if self._current_scope is not None:
                    self._current_scope[interface] = instance
                return cast("T", instance)

            # Check if service is registered as singleton
            if interface in self._services:
                implementation = self._services[interface]
                resolving.append(interface)
                try:
                    instance = self._create_instance(implementation)
                finally:
                    resolving.pop()
                self._singletons[interface] = instance
                return cast("T", instance)

            # Check if service is registered as transient
            if interface in self._factories:
                implementation = self._factories[interface]
                resolving.append(interface)
                try:
                    return cast("T", self._create_instance(implementation))
                finally:
                    resolving.pop()

            raise ValueError(f"Service {interface} not registered")

    def _resolve_annotation(self, owner: Any, param_name: str, annotation: Any) -> Any:
        """Resolve a possibly string (deferred) annotation to an actual type.

        With ``from __future__ import annotations`` constructor annotations are
        strings; ``typing.get_type_hints`` evaluates them in the owner's module
        namespace (QA-07). Unresolvable annotations are returned unchanged.
        """

        if not isinstance(annotation, str):
            return annotation
        try:
            # ``inspect.isclass`` narrows for mypy where ``isinstance(x, type)``
            # does not; the constructor is the unbound function for classes.
            constructor: Any = owner.__init__ if inspect.isclass(owner) else owner
            hints = typing.get_type_hints(constructor)
        except Exception:
            return annotation
        return hints.get(param_name, annotation)

    def _create_instance(self, implementation: type[T] | Callable[[], T]) -> T:
        """Create instance, resolving constructor parameters from the container.

        A parameter keeps its declared default when the dependency cannot be
        resolved; only a required (no-default) parameter raises.
        """
        constructor = implementation.__init__ if inspect.isclass(implementation) else implementation
        sig = inspect.signature(constructor)

        kwargs = {}
        for param_name, param in sig.parameters.items():
            if inspect.isclass(implementation) and param_name == "self":
                continue
            if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue

            annotation = self._resolve_annotation(implementation, param_name, param.annotation)
            if annotation is not inspect.Parameter.empty:
                try:
                    kwargs[param_name] = self.resolve(annotation)
                    continue
                except ValueError as exc:
                    if "Circular dependency detected:" in str(exc):
                        raise
                    if param.default != inspect.Parameter.empty:
                        continue  # keep the declared default
                    raise ValueError(
                        f"Unable to resolve required dependency '{param_name}' "
                        f"for {getattr(implementation, '__name__', implementation)}"
                    ) from exc
            if param.default == inspect.Parameter.empty:
                raise ValueError(
                    f"Unable to resolve required dependency '{param_name}' "
                    f"for {implementation.__name__}: missing annotation"
                )

        return implementation(**kwargs)

    def _clear_registration(self, interface: type[Any]) -> None:
        """Clear previous registrations and cached instances for an interface."""
        self._services.pop(interface, None)
        self._factories.pop(interface, None)
        self._singletons.pop(interface, None)
        self._scoped_services.pop(interface, None)
        if self._current_scope is not None:
            self._current_scope.pop(interface, None)

    @contextmanager
    def create_scope(self) -> Any:
        """Create a new dependency scope bound to the current context.

        Nesting restores the previous scope on exit; sibling tasks or threads
        entering their own scope get an independent instance table.
        """
        token = self._scope_var.set({})
        try:
            yield self
        finally:
            self._scope_var.reset(token)

    def clear(self) -> None:
        """Clear all registered services."""
        with self._lock:
            self._services.clear()
            self._factories.clear()
            self._singletons.clear()
            self._scoped_services.clear()
            self._scope_var.set(None)


# Global container instance
_global_container = DIContainer()


def injectable(interface: type[T]) -> Callable[[type[T]], type[T]]:
    """Decorator to register a class as injectable."""

    def decorator(cls: type[T]) -> type[T]:
        _global_container.register_transient(interface, cls)
        return cls

    return decorator


def singleton(interface: type[T]) -> Callable[[type[T]], type[T]]:
    """Decorator to register a class as singleton."""

    def decorator(cls: type[T]) -> type[T]:
        _global_container.register_singleton(interface, cls)
        return cls

    return decorator


def scoped(interface: type[T]) -> Callable[[type[T]], type[T]]:
    """Decorator to register a class as scoped."""

    def decorator(cls: type[T]) -> type[T]:
        _global_container.register_scoped(interface, cls)
        return cls

    return decorator


def inject(interface: type[T]) -> T:
    """Inject a dependency."""
    return _global_container.resolve(interface)


class _Deferred:
    """Sentinel default for ``inject()``-style parameters (QA-07).

    ``param: I = inject(I)`` resolves at *definition* time and captures the
    instance current then, so re-registering the dependency never reaches
    services created later. ``param: I = Deferred(I)`` keeps the call-site
    ergonomics but resolves on construction: explicit arguments always win and
    re-registration takes effect for every new instance.
    """

    __slots__ = ("interface",)

    def __init__(self, interface: type[Any]) -> None:
        self.interface = interface

    def resolve(self) -> Any:
        return _global_container.resolve(self.interface)


def Deferred(interface: type[T]) -> Any:
    """Return a lazily resolved default for ``interface`` (QA-07)."""

    return _Deferred(interface)


def is_deferred(value: Any) -> bool:
    """Whether ``value`` is a :func:`Deferred` sentinel."""

    return isinstance(value, _Deferred)


def resolve_deferred(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Replace :func:`Deferred` sentinels in ``kwargs`` with resolved instances."""

    return {k: (v.resolve() if isinstance(v, _Deferred) else v) for k, v in kwargs.items()}


def inject_method(func: Callable[P, T]) -> Callable[P, T]:
    """Decorator to inject dependencies into method parameters."""
    sig = inspect.signature(func)

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        # Bind what the caller supplied (positional *and* keyword); only the
        # remaining parameters are resolved from the container (QA-07).
        try:
            bound = sig.bind_partial(*args, **kwargs)
            supplied = set(bound.arguments)
        except TypeError:
            supplied = set(kwargs)
            bound = None
        if bound is not None:
            for name, param in sig.parameters.items():
                if param.kind is inspect.Parameter.VAR_KEYWORD and name in supplied:
                    supplied.update(bound.arguments.get(name, {}))

        for param_name, param in sig.parameters.items():
            if param_name in supplied or param.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                continue

            annotation = _global_container._resolve_annotation(func, param_name, param.annotation)
            if annotation is not inspect.Parameter.empty:
                try:
                    kwargs[param_name] = _global_container.resolve(annotation)
                    continue
                except ValueError as exc:
                    if "Circular dependency detected:" in str(exc):
                        raise
                    if param.default != inspect.Parameter.empty:
                        continue  # keep the declared default
                    raise ValueError(
                        f"Unable to resolve required dependency '{param_name}' for {func.__name__}"
                    ) from exc
            if param.default == inspect.Parameter.empty:
                raise ValueError(
                    f"Unable to resolve required dependency '{param_name}' "
                    f"for {func.__name__}: missing annotation"
                )

        return cast("T", func(*args, **kwargs))

    return wrapper


class Container:
    """Legacy compatibility wrapper."""

    _instance: Container | None = None
    _instance_lock = threading.Lock()

    def __new__(cls) -> Container:
        """__new__ method"""
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        """__init__ method"""
        if not hasattr(self, "_initialized"):
            self._container = DIContainer()
            self._initialized = True

    def register(
        self, interface: type[T], implementation: type[T], lifetime: str = "transient"
    ) -> None:
        """Register a service with specified lifetime."""
        if lifetime == "singleton":
            self._container.register_singleton(interface, implementation)
        elif lifetime == "transient":
            self._container.register_transient(interface, implementation)
        elif lifetime == "scoped":
            self._container.register_scoped(interface, implementation)
        else:
            raise ValueError(f"Invalid lifetime: {lifetime}")

    def resolve(self, interface: type[T]) -> T:
        """Resolve a service."""
        return self._container.resolve(interface)

    def create_scope(self) -> Any:
        """Create a new scope."""
        return self._container.create_scope()
