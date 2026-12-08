# Acceptance

- AC-01: Export all four functions with the signatures in `spec.patch`.
- AC-02: Add a new incomplete task at the beginning, using existing title validation, UUID and UTC creation time. Allow duplicate titles.
- AC-03: Rename an existing task using existing title normalization and validation; preserve other fields and order.
- AC-04: Set completion to the requested boolean; preserve title, ID, creation time and order.
- AC-05: Remove only the matching task; preserve remaining order.
- AC-06: Missing IDs and unchanged rename/completion return the original collection. Missing-ID rename is a no-op even for an invalid title.
- AC-07: Never mutate the input array or task objects, including on invalid input. Invalid titles on add or existing-ID rename throw `RangeError`.
