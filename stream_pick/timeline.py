"""Time coordinates for a zoomable local editor, independent of Tk."""
from __future__ import annotations

from bisect import bisect_left, bisect_right


class Timeline:
    def __init__(self, duration):
        self.duration = self.span = duration
        self.start = 0.

    def at(self, ratio):
        return self.start + min(1., max(0., ratio)) * self.span

    def ratio(self, t):
        return (t - self.start) / self.span

    def _center(self, t):
        self.start = min(self.duration - self.span, max(0., t - self.span/2))

    def zoom(self, factor, t):
        self.span = min(self.duration, max(2., self.span/factor)) if factor else self.duration
        self._center(t)

    def follow(self, cursor):
        if not self.start <= cursor <= self.start+self.span:
            self._center(cursor)

    def scores(self, samples, count):
        """Recorder and offline detection both store samples in media-time order."""
        bins = [0]*count
        if samples:
            a = bisect_left(samples, self.start, key=lambda r: r[0])
            b = bisect_right(samples, self.start+self.span, key=lambda r: r[0])
            for j in range(a, b):
                t, score, loop = samples[j]
                if not loop:
                    i = min(count-1, max(0, int(self.ratio(t)*count)))
                    bins[i] = max(score, bins[i])
        return bins
