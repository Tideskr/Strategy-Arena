"""A per-seed capacity bound; never lends a process to another strategy."""
from collections import OrderedDict


class GuestPool:
    """Lazy LRU over a single seed's entrants.

    Only one caller (the seed engine) uses a pool at a time. Cap slots before
    starting a guest; a timeout/crash may release its slot before the next call.
    Evict only a finished decision, never an in-flight one or a different seed.
    """

    def __init__(self, guests, max_live):
        if type(max_live) is not int or max_live < 2:
            raise ValueError('max_live must be an integer of at least 2')
        self.guests = guests
        self.max_live = max_live
        if any(g.proc is not None for g in guests.values()):
            raise ValueError('pool requires fresh guests')
        self._active = OrderedDict()
        self._closed = False
        self.starts = 0
        self.evictions = 0
        self.peak_live = 0

    @property
    def live(self):
        """Current number of occupied/reserved slots."""
        return len(self._active)

    @staticmethod
    def _teardown(guest):
        guest.close()
        if guest.proc is not None:
            raise RuntimeError("guest cleanup did not release its process")

    def call(self, entrant, args, seed):
        if self._closed:
            raise RuntimeError('guest pool is closed')
        guest = self.guests[entrant]
        if entrant in self._active:
            self._active.move_to_end(entrant)
        else:
            if len(self._active) == self.max_live:
                old, victim = next(iter(self._active.items()))
                self._teardown(victim)  # Do not admit another container if teardown fails.
                del self._active[old]
                self.evictions += 1
            self._active[entrant] = guest
            self.peak_live = max(self.peak_live, len(self._active))
        if guest.proc is None:
            self.starts += 1
        try:
            return guest.call(args, seed)
        finally:
            if guest.proc is None:
                self._active.pop(entrant, None)

    def close(self):
        self._closed = True
        error = None
        for entrant, guest in list(self._active.items()):
            try:
                self._teardown(guest)
            except Exception as exc:
                error = error or exc
            else:
                del self._active[entrant]
        if error is not None:
            raise error

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        self.close()
