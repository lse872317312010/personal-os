# Offline replay of the M1 event fixtures

Run these commands in `test_contract/runner_dart` with Dart 3.3.4, as in the core workflow.

```sh
dart pub get
dart test
dart run bin/contract_test.dart --manifest ../manifest.json
```

The v2 report identifies the adapter as `dart-in-memory-fixture-v2`. Each check reports an event ID and occurrence, or a one-based assertion index in the fixture. Projection values and input payloads stay out of the report. Exit 1 indicates a failure and 64 indicates invalid CLI usage. As in v1, 0 can include unsupported checks. Inspect the JSON status and counts. The test suite also runs the [manifest](../manifest.json) twice and compares the reports.

## Rebuilding the starting state

Each sequence starts with a new in-memory store. An optional `setup` lists ranges from earlier fixture files in audit order. Both end IDs must identify a single occurrence. The runner replays the inclusive ranges through the same policy checks and reducer before testing the sequence. It stops on a missing, ambiguous, repeated, reversed or rejected prerequisite. Only the tested sequence contributes to its audit assertions and event counts.

| Sequence | Setup | Reason |
| --- | --- | --- |
| S1 | Empty | Creates the baseline and plan |
| S2 | S1 through E16 | Needs the confirmed claim and active plan. S2 supplies its own task creation |
| S3 | S1 through E06 | Needs the original grant, source and confirmed claim |
| S4 | S1 through E17, then S2 E02–E04 | Needs a task in progress with a recorded execution. S4 supplies both completion occurrences |

The decoder retains compact fixture references and supplies the execution reference alias used by the reducer. It checks the event ID and occurrence of each expectation. The adapter obtains actual outcomes before comparing the disposition and any declared reason.

## What the checks mean

* The in-memory adapter owns persistence, duplicate content checks and lifecycle transitions. The replay uses the policy package for persistence and protected actors. Its additional consent checks cover the recorded lifecycle and explicit projection revision. Compact fixture references do not establish real authority, identity, purpose, resource scope or validity dates.
* The synthetic incompatibility rule is specific to this test vocabulary. For a late constraint the runner separately replays stored events in occurrence order, breaking ties by audit sequence. It flags an unresolved validation conflict if a later task on that active plan was already recorded as completed. It keeps the original audit and plan pointer. This verifies a fixture interaction without installing a conflict resolver in any client.
* The runner checks a bounded set of stored states, reference chains, dates, audit entries, outbox effects and conflict observations. Unknown projection paths remain unsupported even when the expected value is null. Error reports omit paths and input values.
* The current corpus leaves six checks unsupported. S1 lacks full grant validation. S2 lacks the current claim selector, the point at which it changes and exclusion from live recommendations. S3 lacks physical deletion and snapshot exclusion evidence. These require the corresponding application or storage implementations. The runner does not certify device behavior, schema completeness or RFC 8785 canonicalization.

The synthetic sequences and expected results are kept in [the original fixtures](../../fixtures/event_sequences). No real event log or database is needed.
