"""Thread-safe bounded cache for immutable generated vector assets."""
from __future__ import annotations
from collections import OrderedDict
from threading import RLock
from typing import Callable, Hashable, TypeVar
from .assets import VectorAsset
T=TypeVar("T",bound=VectorAsset)

class VectorAssetCache:
    """LRU cache with explicit stable keys and observable hit/miss counters.

    Keys should include generator identity, normalized parameters and seed.
    The cache does not hash mutable external state or infer equivalence from IDs.
    """
    def __init__(self,max_entries:int=256)->None:
        if not isinstance(max_entries,int) or max_entries<1: raise ValueError("max_entries must be a positive integer")
        self.max_entries=max_entries; self._items:OrderedDict[Hashable,VectorAsset]=OrderedDict(); self._lock=RLock()
        self.hits=0; self.misses=0
    def get_or_create(self,key:Hashable,factory:Callable[[],T])->T:
        hash(key)
        with self._lock:
            found=self._items.get(key)
            if found is not None:
                self.hits+=1; self._items.move_to_end(key); return found  # type: ignore[return-value]
            self.misses+=1
        # Generate outside lock so expensive factories do not block cache hits.
        value=factory()
        if not isinstance(value,VectorAsset): raise TypeError("factory must return VectorAsset")
        with self._lock:
            # A concurrent caller may have won the race; return canonical cached value.
            found=self._items.get(key)
            if found is not None:
                self._items.move_to_end(key); return found  # type: ignore[return-value]
            self._items[key]=value
            while len(self._items)>self.max_entries: self._items.popitem(last=False)
            return value
    def clear(self)->None:
        with self._lock: self._items.clear(); self.hits=0; self.misses=0
    def __len__(self)->int:
        with self._lock: return len(self._items)

__all__=["VectorAssetCache"]
