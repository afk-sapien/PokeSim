# Bundle 10 is parked

This branch keeps batch six bundle 10 ("Keep a Gen I development excursion the goal on the steps between
decisions", commit 90ae764e) on the PR 4 head it was gated with. It is never merged. PR 4 ships the other six
bundles without it.

## Why it is parked

The PR 4 gate on this head failed on one rung. The paired row, line 14 of `raw/pr4-gate-blue-badges6-head.txt`
in the batch six work folder:

```
blue/badges_6: +3.84 points wasted on the mean of 23 paired seeds against the merge base 43e7af4d, standard error 1.60, median +2.40, over the 1.0 point limit
```

## Cause

Excursion battles read the train_partner TRAIN stance. With the excursion kept as the goal between decisions,
a battle during the excursion takes its kind from the train_partner pick (TRAIN) and not from the pick that
started the excursion. TRAIN fights wild battles that the pick's own kind may flee, so the run spends more
frames fighting and healing. This changes play, not only the span labels.

## The way back

A fix that keeps the pick's goal kind for battles during an excursion, under its own gate, in a later batch.
