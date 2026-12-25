"""Compare live sibling models without importing a framework or collecting tensor values."""

from __future__ import annotations


def _registered(module):
    for kind, name in (("parameter", "named_parameters"), ("buffer", "named_buffers")):
        for label, tensor in getattr(module, name)():
            yield f"{kind}:{label}", tensor


def _storage(tensor):
    # Report a shared allocation even if two views use disjoint ranges.
    # Devices with no physical storage and layouts such as sparse COO may be opaque.
    try:
        s = tensor.untyped_storage()
        address = int(s.data_ptr())
        return (str(tensor.device), address) if address and s.nbytes() > 0 else None
    except (AttributeError, NotImplementedError, RuntimeError, ValueError, TypeError):
        return None


def compare_modules(first, second):
    """Find cross-instance tensor identity and nonempty storage aliasing.

    Supply two *live* models built independently on the same device. This only
    inspects registered parameters and buffers, using their canonical names.
    Both models must be trusted. No cloning, device transfer or training occurs.
    """
    if first is second:
        raise ValueError("Expected two separate model instances")
    left = list(_registered(first))
    right = list(_registered(second))
    opaque = []
    owners = {}
    objects = {}
    for label, tensor in left:
        objects[id(tensor)] = label
        key = _storage(tensor)
        if key is None:
            opaque.append(["first", label])
        else:
            owners.setdefault(key, []).append(label)
    shared = []
    for label, tensor in right:
        same = objects.get(id(tensor))
        if same is not None:
            shared.append(dict(first=same, second=label, reason="same_tensor"))
        key = _storage(tensor)
        if key is None:
            opaque.append(["second", label])
        for source in owners.get(key, ()):
            if source != same:
                shared.append(dict(first=source, second=label, reason="shared_storage"))
    return dict(first=len(left), second=len(right), shared=shared, opaque=opaque)
