"""Forecasts, and the evidence for whether to believe them.

- ``direction`` -- next-session up/down classification (pooled logistic
  baseline, walk-forward evaluated). Measured result so far: no skill over
  the base rate.
- ``distribution`` -- full return distributions per horizon (analog,
  Markov, DTMC, HMM), with calibration; brought in from market_lab_sim.

Every model is judged the same way: walk-forward, purged, against a base
rate, with an interval that resamples dates rather than rows.
"""
