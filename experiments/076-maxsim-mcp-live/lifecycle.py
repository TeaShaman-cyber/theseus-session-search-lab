"""Owned disposable synthetic collection reconciliation, not production lifecycle."""


def cleanup_collection(api, inventory, before, name, *, attempted):
    if attempted:
        if name in before:
            raise RuntimeError("COLLECTION_OWNERSHIP")
        if name in inventory():
            if api("/collections/" + name, method="DELETE") is not True:
                raise RuntimeError("DELETE")
    if inventory() != before:
        raise RuntimeError("INVENTORY_RESTORE")
