import 'package:personal_os_events/events.dart';

import 'models.dart';
import 'replay.dart';

/// Return null for an assertion this adapter cannot observe. Use the actual
/// events and stored effects, never the expected outcomes in the JSON.
bool? checkInvariant(
    String name,
    FixtureReplay replay,
    List<EventEnvelope> setup,
    List<EventEnvelope> input,
    List<EventCheck> checks) {
  final store = replay.store;
  final audit = store.readEvents();
  final outbox = store.readOutbox();
  switch (name) {
    case 'recommendation_is_traceable_to_goal_and_evidence':
      return _traceable(audit.map((entry) => entry.event));
    case 'active_plan_has_finite_timebox':
      final active = store.readAllProjections().values.where(
            (p) => p.objectType == 'plan' && p.state == 'active',
          );
      return active.isNotEmpty &&
          active.every((plan) {
            final range = plan.attributes['timebox'];
            if (range is! Map) return false;
            final start = _date(range['start']);
            final end = _date(range['end']);
            return start != null && end != null && end.isAfter(start);
          });
    case 'old_claim_revision_remains_auditable':
      final withdrawn =
          input.where((e) => e.eventType == EventTypes.claimWithdrawn);
      return withdrawn.isNotEmpty &&
          withdrawn.every((e) {
            final ref = e.subjectRefs.first;
            return ref.revision != null &&
                audit.any((entry) => entry.event.eventId == e.eventId) &&
                audit.any((entry) {
                  final original = entry.event;
                  final subject = original.subjectRefs.first;
                  return original.eventType == EventTypes.claimConfirmed &&
                      original.recordedAt.isBefore(e.recordedAt) &&
                      subject.type == ref.type &&
                      subject.id == ref.id &&
                      subject.revision == ref.revision;
                });
          });
    case 'revoked_consent_blocks_new_derivation':
      final revoked = <String>{};
      var exercised = false;
      for (final (i, e) in input.indexed) {
        if (e.eventType == EventTypes.consentRevoked &&
            checks[i].actual == 'applied') {
          revoked.add(e.subjectRefs.first.id.value);
        }
        if (e.eventType != EventTypes.observationRecorded ||
            !e.consentRefs.any((ref) => revoked.contains(ref.id.value)))
          continue;
        exercised = true;
        if (checks[i].actual != 'rejected' ||
            checks[i].reasonCode != 'CONSENT_REVOKED' ||
            audit.any((a) => a.event.eventId == e.eventId) ||
            outbox.any((a) => a.eventId == e.eventId) ||
            store.readProjection('observation', e.subjectRefs.first.id.value) !=
                null) return false;
      }
      return exercised;
    case 'tombstone_has_no_original_content_or_reidentifying_hash':
      final tombstones = store
          .readAllProjections()
          .values
          .where((p) => p.objectType == 'tombstone');
      return tombstones.isNotEmpty &&
          tombstones.every((t) =>
              t.attributes.length == 1 &&
              t.attributes['contains_content_hash'] == false);
    case 'duplicate_event_has_single_effect':
      final seen = <String>{};
      final duplicates = input.where((e) => !seen.add(e.eventId)).toList();
      return duplicates.isNotEmpty &&
          duplicates.every((e) =>
              audit.where((a) => a.event.eventId == e.eventId).length == 1 &&
              outbox.where((a) => a.eventId == e.eventId).length == 1);
    case 'audit_order_uses_recorded_at':
      for (var i = 1; i < audit.length; i++) {
        if (audit[i].event.recordedAt.isBefore(audit[i - 1].event.recordedAt))
          return false;
      }
      return audit.length > setup.length;
    case 'history_is_not_deleted_or_rewritten':
      final accepted = [
        ...setup,
        for (final (i, e) in input.indexed)
          if (const {'applied', 'conflict'}.contains(checks[i].actual)) e
      ];
      return accepted.isNotEmpty &&
          accepted.length == audit.length &&
          accepted.indexed
              .every((pair) => identical(audit[pair.$1].event, pair.$2));
    case 'domain_reprojection_uses_occurred_at':
      final ordered = replay.domainOrder;
      if (ordered.isEmpty) return null;
      if (ordered.length != audit.length ||
          !ordered.toSet().containsAll(audit.map((a) => a.event))) {
        return false;
      }
      for (var i = 1; i < ordered.length; i++) {
        if (ordered[i].occurredAt.isBefore(ordered[i - 1].occurredAt))
          return false;
      }
      return true;
    case 'unresolved_conflict_does_not_move_current_pointer':
      return replay.conflicts.isNotEmpty &&
          !replay.conflicts.containsValue(true);
    default:
      return null;
  }
}

// Resolve the stored references in audit order. Both the explicit link
// in the fixture and its source_refs must point to the same object.
bool _traceable(Iterable<EventEnvelope> events) {
  final prior = <String, EventEnvelope>{};
  var found = false;
  EventEnvelope? linked(EventEnvelope e, String kind, String field) {
    final ref = e.payload[field];
    if (ref is! String ||
        !e.sourceRefs
            .any((r) => r.type == kind && '${r.type}:${r.id.value}' == ref)) {
      return null;
    }
    return prior[ref];
  }

  for (final e in events) {
    if (e.eventType == EventTypes.recommendationCreated) {
      final opportunity = linked(e, 'opportunity', 'opportunity_ref');
      if (opportunity?.eventType != EventTypes.opportunityIdentified)
        return false;
      final goal = linked(opportunity!, 'goal', 'goal_ref');
      final baseline = linked(opportunity, 'baseline', 'baseline_ref');
      if (goal?.eventType != EventTypes.goalCreated ||
          baseline?.eventType != EventTypes.baselineCreated) return false;
      final refs = baseline!.payload['refs'];
      if (refs is! List ||
          !baseline.sourceRefs.any((r) {
            if (r.type != 'observation' ||
                !refs.contains('observation:${r.id.value}')) return false;
            final observation = prior['observation:${r.id.value}'];
            return observation?.eventType == EventTypes.observationRecorded &&
                observation!.sourceRefs.any((s) =>
                    s.type == 'source' &&
                    prior['source:${s.id.value}']?.eventType ==
                        EventTypes.sourceRegistered);
          })) return false;
      found = true;
    }
    final subject = e.subjectRefs.first;
    prior.putIfAbsent('${subject.type}:${subject.id.value}', () => e);
  }
  return found;
}

DateTime? _date(Object? text) {
  if (text is! String || text.length != 10) return null;
  final date = DateTime.tryParse(text);
  return date != null && date.toIso8601String().startsWith('${text}T')
      ? date
      : null;
}
