# Studio Monitor implementation plan

Implement the approved Monitor preview for issue #3 with a read-only loopback service and local static assets. The Designer tab displays the approved placeholder.

- Exercise checkpoint projection, legacy data, bounded incremental reads, HTTP access checks, and path containment with regression tests.
- Add the Studio CLI command and API. Expose graph structure and execution evidence without returning resolved prompts, commands, or project paths.
- Connect the approved interface to polling, URL-based run selection, the workflow board, history, logs, and reported usage.
- Verify with the existing test suite and a real command-only run. Check desktop and narrow browser layouts where available.
