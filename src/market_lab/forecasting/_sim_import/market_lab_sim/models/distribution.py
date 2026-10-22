"""All forecast outputs are derived from the same weighted empirical CDF."""
from __future__ import annotations

import numpy as np


class Distribution:
    def __init__(self, returns, weights=None, *, high=None, low=None, peak=None, trough=None):
        self.values = np.asarray(returns, dtype=float)
        if self.values.ndim != 1 or not len(self.values) or not np.isfinite(self.values).all():
            raise ValueError("Distribution needs a nonempty finite vector of returns.")
        if (self.values <= -1).any():
            raise ValueError("Simple returns cannot be <= -100%.")
        w = np.ones(len(self.values)) if weights is None else np.asarray(weights, dtype=float)
        if w.shape != self.values.shape or not np.isfinite(w).all() or (w < 0).any() or w.sum() <= 0:
            raise ValueError("Invalid probability weights.")
        self.weights = w / w.sum()
        order = np.argsort(self.values)
        self.sorted_values, self.sorted_weights = self.values[order], self.weights[order]
        self.cumulative = np.cumsum(self.sorted_weights)
        self.cumulative[-1] = 1.0
        self.high = None if high is None else np.asarray(high, dtype=float)
        self.low = None if low is None else np.asarray(low, dtype=float)
        self.peak, self.trough = peak, trough
        for v in (self.high, self.low):
            if v is not None and (v.shape != w.shape or not np.isfinite(v).all()):
                raise ValueError("Invalid path extremum samples.")

    def probability(self, event):
        return float(self.weights @ np.asarray(event, dtype=float))

    def cdf(self, value, *, side="right"):
        """CDF (right) or its left limit, preserving probability at ties."""
        index = np.searchsorted(self.sorted_values, value, side=side)
        return np.r_[0.0, self.cumulative][index]

    def extrema(self, kind):
        explicit = self.peak if kind == "high" else self.trough
        values = self.high if kind == "high" else self.low
        return explicit if explicit is not None else (None if values is None else Distribution(values, self.weights))

    def quantile(self, q):
        # Inverse discrete CDF, so quantiles and event probabilities agree at atoms.
        return float(self.sorted_values[np.searchsorted(self.cumulative, q, side="left").clip(0, len(self.values)-1)])

    def crps(self, observation):
        first = np.dot(self.weights, abs(self.values - observation))
        half_pair = np.sum(self.sorted_weights * self.sorted_values * (2 * self.cumulative - self.sorted_weights - 1))
        return float(max(0, first - half_pair))

    def summary(self, spot, *, quantiles, thresholds, intervals, confidence):
        tail = 1 - confidence
        # Integrate exactly tail probability mass, including fractional weight at the boundary.
        prior = self.cumulative - self.sorted_weights
        mass = np.maximum(0, np.minimum(self.cumulative, tail) - np.minimum(prior, tail))
        shortfall = -float(np.dot(mass, self.sorted_values) / tail)
        peak, trough = self.extrema("high"), self.extrema("low")
        bins = []
        for x in thresholds:
            item = {"return_threshold": x, "price_threshold": spot * (1 + x),
                    "p_terminal_le": self.probability(self.values <= x),
                    "p_terminal_gt": self.probability(self.values > x),
                    "p_terminal_ge": self.probability(self.values >= x)}
            if peak is not None:
                item["p_touch_or_exceed"] = peak.probability(peak.values >= x)
            if trough is not None:
                item["p_touch_or_fall_below"] = trough.probability(trough.values <= x)
            bins.append(item)
        mean = float(self.weights @ self.values)
        out = {"expected_return": mean, "expected_price": spot * (1 + mean),
               "p_up": self.probability(self.values > 0), "p_down": self.probability(self.values < 0),
               "p_flat": self.probability(self.values == 0),
               "quantiles": [{"q": q, "return": self.quantile(q), "price": spot * (1 + self.quantile(q))} for q in sorted(quantiles)],
               "intervals": [{"coverage": p, "lower_return": self.quantile((1-p)/2),
                              "upper_return": self.quantile((1+p)/2),
                              "lower_price": spot * (1+self.quantile((1-p)/2)),
                              "upper_price": spot * (1+self.quantile((1+p)/2))} for p in intervals],
               "risk": {"confidence": confidence, "var_loss": -self.quantile(tail), "expected_shortfall_loss": shortfall},
               "thresholds": bins,
               "cdf": [{"return": self.quantile(q), "q": float(q)} for q in np.linspace(.001, .999, 101)]}
        return out


def mixture(a, b, weight):
    return Distribution(np.r_[a.values, b.values], np.r_[a.weights * weight, b.weights * (1-weight)],
                        high=np.r_[a.high, b.high], low=np.r_[a.low, b.low])
