import 'dart:convert';
import 'dart:io';

import 'package:personal_os_contract_runner/contract_runner.dart';
import 'package:personal_os_contract_runner/src/replay.dart';
import 'package:personal_os_events/events.dart';
import 'package:test/test.dart';

void main() {
  const manifest = '../manifest.json';
  final fixtures = <String, FixtureDocument>{};
  final setup = <String, List<EventEnvelope>>{};
  final sources = <String, String>{};
  setUpAll(() async {
    for (final entry in await loadFixtureEntries(manifest)) {
      final text = await File(entry.path).readAsString();
      final f = decodeFixture(text);
      setup[f.sequenceId] = setupEvents(entry.setup, fixtures);
      fixtures[f.sequenceId] = f;
      sources[f.sequenceId] = text;
    }
  });

  FixtureReport replay(String id, String text) =>
      runFixture(decodeFixture(text), setup: setup[id]!);

  String editEvent(
      String sequence, String id, void Function(Map<String, Object?>) change) {
    final root = jsonDecode(sources[sequence]!) as Map<String, Object?>;
    final events = root['events'] as List<Object?>;
    change(events
        .whereType<Map<String, Object?>>()
        .firstWhere((e) => e['event_id'] == id));
    return jsonEncode(root);
  }

  Map<String, Object?> payload(Map<String, Object?> e) =>
      e['payload'] as Map<String, Object?>;

  test('all declared events replay twice in independent stores', () async {
    final a = await runManifest(manifest);
    final b = await runManifest(manifest);
    expect(encodeStableReport(a), encodeStableReport(b));
    expect(a.fixtures.map((r) => r.sequenceId), ['S1', 'S2', 'S3', 'S4']);
    expect(a.hasFailures, isFalse);
    final events = a.fixtures
        .expand((r) => r.checks)
        .where((c) => !c.eventId.startsWith('<'));
    expect(events, hasLength(40));
    expect(events.map((c) => c.status), everyElement(CheckStatus.pass));
    expect(a.fixtures.map((r) => r.status), [
      CheckStatus.unsupported,
      CheckStatus.unsupported,
      CheckStatus.unsupported,
      CheckStatus.pass,
    ]);
    final checks = a.fixtures.expand((r) => r.checks);
    expect(
        checks.where((c) =>
            c.eventId.startsWith('<projection-') &&
            c.status == CheckStatus.pass),
        hasLength(21));
    expect(checks.where((c) => c.reasonCode == 'projection_not_implemented'),
        hasLength(1));
    expect(checks.where((c) => c.reasonCode == 'invariant_not_implemented'),
        hasLength(5));
    expect(
        checks.where((c) =>
            c.eventId.startsWith('<invariant-') &&
            c.status == CheckStatus.pass),
        hasLength(10));
  });

  test('setup cannot select missing, ambiguous, backward or overlapping events',
      () {
    const ambiguous = (sequenceId: 'S4', first: 'S4-E10', last: 'S4-E11');
    const absent = (sequenceId: 'S1', first: 'absent', last: 'S1-E06');
    const backward = (sequenceId: 'S1', first: 'S1-E02', last: 'S1-E01');
    for (final range in [ambiguous, absent, backward]) {
      expect(() => setupEvents([range], fixtures), throwsFormatException);
    }
    final prior = setup['S3']!;
    expect(() => runFixture(fixtures['S3']!, setup: [...prior, prior.last]),
        throwsFormatException);
    expect(() => runFixture(fixtures['S3']!, setup: prior.reversed.toList()),
        throwsFormatException);
  });

  test('empty corpus and invalid setup fail without printing the input',
      () async {
    final dir = await Directory.systemTemp.createTemp('pos-fixture-');
    addTearDown(() => dir.delete(recursive: true));
    final file = File('${dir.path}/manifest.json');
    for (final invalid in [
      '{"fixtures":[]}',
      '{"fixtures":[{"path":"private-sentinel","setup":false}]}',
      '{"fixtures":[{"path":"private-sentinel"}]}',
    ]) {
      await file.writeAsString(invalid);
      final result = await runManifest(file.path);
      expect(result.hasFailures, isTrue);
      expect(encodeStableReport(result), isNot(contains('private-sentinel')));
    }
  });

  test('revocation blocks the attempted write, projection and outbox', () {
    final replay = FixtureReplay();
    for (final event in setup['S3']!) {
      expect(replay.apply(event).actual, 'applied');
    }
    final events = fixtures['S3']!.events;
    expect(replay.apply(events.first).actual, 'applied');
    final before = replay.store.readEvents().length;
    final result = replay.apply(events[1]);
    expect(result, (actual: 'rejected', reason: 'CONSENT_REVOKED'));
    expect(replay.store.readEvents(), hasLength(before));
    expect(replay.store.readOutbox(), hasLength(before));
    expect(replay.store.readProjection('observation', 'O3'), isNull);
    expect(replay.store.readProjection('observation', 'O1'), isNotNull);
    final missing = FixtureReplay().apply(events[1]);
    expect(missing.reason, 'CONSENT_MISSING');
  });

  test('changing the reason, not only the disposition, must fail', () {
    final report = replay(
        'S3', sources['S3']!.replaceAll('CONSENT_REVOKED', 'CONSENT_EXPIRED'));
    expect(report.checks[1].status, CheckStatus.fail);
    expect(report.checks[1].reasonCode, 'CONSENT_REVOKED');
    final absent =
        editEvent('S3', 'S3-E02', (e) => e['consent_refs'] = ['consent:other']);
    final changed = replay('S3', absent);
    expect(changed.checks[1].status, CheckStatus.fail);
    expect(changed.checks[1].reasonCode, 'CONSENT_MISSING');
  });

  test('a duplicate must have the same content and occurrence number', () {
    final text = sources['S4']!;
    expect(
        () => decodeFixture(
            text.replaceFirst('"occurrence":2', '"occurrence":1')),
        throwsFormatException);
    final changed = replay('S4',
        editEvent('S4', 'S4-E10', (e) => e['source_refs'] = ['execution:E2']));
    expect(changed.checks[1].status, CheckStatus.fail);
    expect(changed.checks[1].actual, 'rejected');
  });

  test('domain replay preserves the original audit and plan pointer', () {
    final replay = FixtureReplay();
    final history = setup['S4']!;
    for (final event in history) {
      expect(replay.apply(event).actual, 'applied');
    }
    final before = replay.store.readProjection('plan', 'P1');
    final events = fixtures['S4']!.events;
    expect(events.map((e) => replay.apply(e).actual).toList(),
        ['applied', 'ignored_duplicate', 'conflict']);
    expect(replay.store.readProjection('plan', 'P1'), same(before));
    expect(replay.store.readProjection('task', 'T1')!.state, 'completed');
    expect(
        replay.store
            .readEvents(afterSequence: history.length)
            .map((e) => e.event.eventId),
        ['S4-E10', 'S4-E11']);
    expect(
        replay.store.readOutbox(afterSequence: history.length), hasLength(2));
  });

  test('unrelated, timely or compatible inputs cannot fabricate conflicts', () {
    for (final text in [
      editEvent(
          'S4', 'S4-E11', (e) => payload(e)['effective_scope'] = 'plan:P2'),
      editEvent(
          'S4', 'S4-E11', (e) => e['occurred_at'] = '2026-08-20T10:03:00Z'),
      editEvent('S4', 'S4-E11', (e) => payload(e)['rule'] = 'unrelated'),
    ]) {
      final report = replay('S4', text);
      expect(report.checks[2].actual, 'applied');
      expect(report.checks[2].status, CheckStatus.fail);
      expect(report.checks[5].status, CheckStatus.fail);
    }
  });

  test('a wrong state fails; an unavailable pointer cannot pass as null', () {
    final text = sources['S3']!;
    final wrong = replay('S3',
        text.replaceFirst('"equals":"revoked"', '"equals":"private-sentinel"'));
    expect(wrong.checks[5].status, CheckStatus.fail);
    expect(jsonEncode(wrong.toJson()), isNot(contains('private-sentinel')));
    final unknown =
        replay('S3', text.replaceFirst('/observations/O3', '/unsupported/O3'));
    expect(unknown.checks[6].status, CheckStatus.unsupported);
  });

  test('an invalid timebox or broken evidence chain is visible', () {
    for (final id in ['S1-E07', 'S1-E12']) {
      final report = replay(
          'S1',
          editEvent('S1', id, (e) {
            final range = payload(e)['timebox'] as Map<String, Object?>;
            range['end'] = '2026-00-01';
          }));
      expect(
          report.checks.firstWhere((c) => c.eventId == '<invariant-2>').status,
          id == 'S1-E12' ? CheckStatus.fail : CheckStatus.pass);
    }
    for (final (id, field) in [
      ('S1-E11', 'opportunity_ref'),
      ('S1-E10', 'goal_ref'),
      ('S1-E10', 'baseline_ref')
    ]) {
      final broken =
          replay('S1', editEvent('S1', id, (e) => payload(e).remove(field)));
      expect(
          broken.checks.firstWhere((c) => c.eventId == '<invariant-3>').status,
          CheckStatus.fail);
    }
  });

  test('a known lifecycle cannot turn an unknown or revoked grant into consent',
      () {
    for (final (refs, code) in [
      (<String>[], 'CONSENT_MISSING'),
      (['consent:C1@9'], 'CONSENT_REVISION_MISMATCH'),
      (['source:C1'], 'CONSENT_MISSING'),
    ]) {
      final report = replay(
          'S1', editEvent('S1', 'S1-E04', (e) => e['consent_refs'] = refs));
      expect(report.checks[3].actual, 'rejected');
      expect(report.checks[3].reasonCode, code);
    }
  });

  test('the native policy handles protected actors and D4 before storage', () {
    for (final (sequence, id, index) in [
      ('S1', 'S1-E02', 1),
      ('S2', 'S2-E09', 8)
    ]) {
      final text = editEvent(
          sequence, id, (e) => e['actor'] = {'id': 'example', 'type': 'model'});
      expect(replay(sequence, text).checks[index].actual, 'rejected');
    }
    final text = editEvent('S1', 'S1-E01', (e) {
      e['event_type'] = 'example.unknown';
      e['sensitivity'] = 'D4';
    });
    expect(
        replay('S1', text).checks.first.reasonCode, 'D4_PERSISTENCE_FORBIDDEN');
  });
}
