# Serato-equivalence fixtures (#525)

One file per gated write type: the library `before`, the `edit`, and what
Serato shows `after` the same edit, crate by crate (type and members in order).
`tests/test_equivalence.py` runs crateCraft's writer on each and compares field
by field. `equivalence.MANIFEST` must match the result.

Every file here is `spec-derived, unverified`: written from the published crate
format notes and the Serato 4 fixtures, not captured from Serato DJ. Replace a
file with a captured one under the same name and set `source` to
`serato-captured`. A capture is taken with Serato DJ, then Serato is quit;
crateCraft does not write during a capture.

`crate_reorder` has no fixture, so that write type stays off.
