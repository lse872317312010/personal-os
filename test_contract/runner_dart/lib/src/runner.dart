import 'dart:convert';
import 'dart:io';

import 'package:personal_os_events/events.dart';

import 'assertions.dart';
import 'decoder.dart';
import 'models.dart';
import 'replay.dart';

Future<CorpusReport> runManifest(String manifestPath) async {
  final List<FixtureEntry> entries;
  try {
    entries = await loadFixtureEntries(manifestPath);
    if (entries.isEmpty) throw const FormatException('empty manifest');
  } on Object catch (error) {
    return CorpusReport([_failure('<manifest>', error)]);
  }
  final sources = <String, FixtureDocument>{};
  final reports = <FixtureReport>[];
  for (final entry in entries) {
    try {
      final fixture = decodeFixture(await File(entry.path).readAsString());
      if ((entry.sequenceId != null &&
              fixture.sequenceId != entry.sequenceId) ||
          sources.containsKey(fixture.sequenceId)) {
        throw const FormatException('unexpected fixture identity');
      }
      final setup = setupEvents(entry.setup, sources);
      reports.add(runFixture(fixture, setup: setup));
      sources[fixture.sequenceId] = fixture;
    } on Object catch (error) {
      reports.add(_failure('<fixture-${reports.length + 1}>', error));
    }
  }
  return CorpusReport(List.unmodifiable(reports));
}

FixtureReport runFixture(
  FixtureDocument fixture, {
  List<EventEnvelope> setup = const [],
}) {
  final replay = FixtureReplay();
  DateTime? last;
  for (final event in setup) {
    if ((last != null && event.recordedAt.isBefore(last)) ||
        replay.apply(event).actual != 'applied') {
      throw const FormatException('invalid fixture history');
    }
    last = event.recordedAt;
  }
  final occurrences = <String, int>{};
  final checks = <EventCheck>[];
  for (final (index, event) in fixture.events.indexed) {
    if (last != null && event.recordedAt.isBefore(last)) {
      throw const FormatException('setup extends beyond fixture');
    }
    final occurrence = occurrences.update(
      event.eventId,
      (value) => value + 1,
      ifAbsent: () => 1,
    );
    final expected = index < fixture.expectedResults.length
        ? fixture.expectedResults[index]
        : 'unspecified';
    final expectedReason = index < fixture.expectedReasons.length
        ? fixture.expectedReasons[index]
        : null;
    final outcome = replay.apply(event);
    final supported = outcome.actual != 'not_run';
    final missingContext = setup.isEmpty &&
        outcome.actual == 'rejected' &&
        (outcome.reason == ReductionReason.missingSubject ||
            outcome.reason == ReductionReason.illegalStateTransition);
    final matches = outcome.actual == expected &&
        (expectedReason == null || outcome.reason == expectedReason);
    checks.add(EventCheck(
      eventId: event.eventId,
      occurrence: occurrence,
      status: !supported || missingContext
          ? CheckStatus.unsupported
          : matches
              ? CheckStatus.pass
              : CheckStatus.fail,
      actual: outcome.actual,
      expected: expected,
      reasonCode: missingContext
          ? 'fixture_requires_unimplemented_projection_or_seed'
          : outcome.reason,
    ));
  }
  for (final (index, assertion) in fixture.assertions.indexed) {
    final value = replay.projection(assertion.path, setup.length);
    final unsupported = identical(value, FixtureReplay.unsupported);
    final matches = !unsupported && _sameValue(value, assertion.expected);
    // No pointer values or user payloads in machine-readable reports.
    checks.add(EventCheck(
      eventId: '<projection-${index + 1}>',
      occurrence: 1,
      status: unsupported
          ? CheckStatus.unsupported
          : matches
              ? CheckStatus.pass
              : CheckStatus.fail,
      actual: unsupported
          ? 'not_run'
          : matches
              ? 'verified'
              : 'mismatch',
      expected: 'verified',
      reasonCode: unsupported ? 'projection_not_implemented' : null,
    ));
  }
  for (final (index, name) in fixture.invariants.indexed) {
    final result = checkInvariant(name, replay, setup, fixture.events, checks);
    checks.add(EventCheck(
      eventId: '<invariant-${index + 1}>',
      occurrence: 1,
      status: result == null
          ? CheckStatus.unsupported
          : result
              ? CheckStatus.pass
              : CheckStatus.fail,
      actual: result == null
          ? 'not_run'
          : result
              ? 'verified'
              : 'mismatch',
      expected: 'verified',
      reasonCode: result == null ? 'invariant_not_implemented' : null,
    ));
  }
  if (fixture.projectionAssertionCount > fixture.assertions.length ||
      fixture.invariantCount > fixture.invariants.length) {
    checks.add(EventCheck(
      eventId: '<fixture-assertions>',
      occurrence: 1,
      status: CheckStatus.unsupported,
      actual: 'not_run',
      expected: 'verified',
      reasonCode: 'projection_and_cross_object_assertions_not_implemented',
    ));
  }
  final summary = <String, int>{'fail': 0, 'pass': 0, 'unsupported': 0};
  for (final check in checks) {
    summary[check.status.name] = summary[check.status.name]! + 1;
  }
  final status = summary['fail']! > 0
      ? CheckStatus.fail
      : summary['unsupported']! > 0
          ? CheckStatus.unsupported
          : CheckStatus.pass;
  return FixtureReport(
    sequenceId: fixture.sequenceId,
    status: status,
    checks: List.unmodifiable(checks),
    summary: Map.unmodifiable(summary),
  );
}

String encodeStableReport(CorpusReport report) =>
    '${jsonEncode(report.toJson())}\n';

FixtureReport _failure(String id, Object error) => FixtureReport(
      sequenceId: id,
      status: CheckStatus.fail,
      checks: [
        EventCheck(
            eventId: '<fixture>',
            occurrence: 1,
            status: CheckStatus.fail,
            actual: 'fixture_error',
            expected: 'valid_fixture',
            reasonCode: error.runtimeType.toString()),
      ],
      summary: const {'fail': 1, 'pass': 0, 'unsupported': 0},
    );

bool _sameValue(Object? a, Object? b) {
  if (a is List && b is List) {
    return a.length == b.length &&
        a.indexed.every((entry) => _sameValue(entry.$2, b[entry.$1]));
  }
  if (a is Map && b is Map) {
    return a.length == b.length &&
        a.keys.every((k) => b.containsKey(k) && _sameValue(a[k], b[k]));
  }
  return a == b;
}
