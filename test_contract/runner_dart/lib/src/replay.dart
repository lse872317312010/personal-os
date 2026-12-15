import 'package:personal_os_domain/domain.dart';
import 'package:personal_os_events/events.dart';
import 'package:personal_os_in_memory/in_memory.dart';
import 'package:personal_os_policy/policy.dart';

import 'models.dart';

const _supportedTypes = <String>{
  EventTypes.sourceRegistered,
  EventTypes.observationRecorded,
  EventTypes.baselineCreated,
  EventTypes.opportunityIdentified,
  EventTypes.recommendationCreated,
  EventTypes.executionRecorded,
  EventTypes.outcomeRecorded,
  EventTypes.constraintRecorded,
  EventTypes.constraintRevised,
  EventTypes.constraintArchived,
  EventTypes.claimProposed,
  EventTypes.claimConfirmed,
  EventTypes.claimDisputed,
  EventTypes.claimExpired,
  EventTypes.claimWithdrawn,
  EventTypes.goalCreated,
  EventTypes.goalActivated,
  EventTypes.goalPaused,
  EventTypes.goalCompleted,
  EventTypes.planDrafted,
  EventTypes.planApproved,
  EventTypes.planActivated,
  EventTypes.planPaused,
  EventTypes.planCompleted,
  EventTypes.planStopped,
  EventTypes.taskPlanned,
  EventTypes.taskReady,
  EventTypes.taskInProgress,
  EventTypes.taskCompleted,
  EventTypes.taskSkipped,
  EventTypes.taskFailed,
  EventTypes.taskStopped,
  EventTypes.consentRequested,
  EventTypes.consentGranted,
  EventTypes.consentRevoked,
  EventTypes.consentExpired,
  EventTypes.reviewCreated,
  EventTypes.reviewUserReviewed,
  EventTypes.reviewAccepted,
  EventTypes.reviewRejected,
  EventTypes.modelRevisionProposed,
  EventTypes.modelRevisionAccepted,
  EventTypes.deletionRequested,
  EventTypes.deletionCompleted,
  EventTypes.conflictDetected,
  EventTypes.conflictResolutionProposed,
  EventTypes.conflictResolved,
  EventTypes.conflictDismissed,
};

/// Select original events only. A fixture may not import a prior verdict or
/// carry over a store containing a different scenario's later actions.
List<EventEnvelope> setupEvents(
    List<SetupRange> ranges, Map<String, FixtureDocument> sources) {
  final result = <EventEnvelope>[];
  for (final range in ranges) {
    final source = sources[range.sequenceId];
    if (source == null) throw const FormatException('missing setup sequence');
    final events = source.events;
    int unique(String id) {
      final index = events.indexWhere((e) => e.eventId == id);
      if (index < 0 || index != events.lastIndexWhere((e) => e.eventId == id)) {
        throw const FormatException('missing or ambiguous setup boundary');
      }
      return index;
    }

    final first = unique(range.first);
    final last = unique(range.last);
    if (first > last) throw const FormatException('reversed setup range');
    result.addAll(events.getRange(first, last + 1));
  }
  return result;
}

typedef Outcome = ({String actual, String? reason});

/// M1 synthetic fixture vocabulary only. This checks the lifecycle of the
/// referenced grant, never confers a permission to process real data.
String? _denial(InMemoryEventStore store, EventEnvelope event) {
  if (event.eventType == EventTypes.consentGranted ||
      event.eventType == EventTypes.reviewAccepted) {
    final decision = authorizeProtectedOperation(
      actor: event.actor,
      operation: event.eventType == EventTypes.consentGranted
          ? ProtectedOperation.grantConsent
          : ProtectedOperation.acceptReview,
    );
    if (!decision.isAllowed) return decision.reasonCode;
  }
  if (event.consentRefs.isEmpty &&
      (event.eventType == EventTypes.planApproved ||
          (event.eventType == EventTypes.observationRecorded &&
              event.sensitivity == Sensitivity.d3))) {
    return PolicyReason.consentMissing;
  }
  for (final ref in event.consentRefs) {
    final consent = store.readProjection('consent', ref.id.value);
    if (ref.type != 'consent' || consent == null)
      return PolicyReason.consentMissing;
    if (consent.state == ConsentState.revoked.name) return 'CONSENT_REVOKED';
    if (consent.state == ConsentState.expired.name)
      return PolicyReason.consentExpired;
    if (consent.state != ConsentState.granted.name)
      return PolicyReason.consentInactive;
    if (ref.revision != null && ref.revision != consent.revision) {
      return PolicyReason.consentRevisionMismatch;
    }
  }
  return null;
}

final class FixtureReplay {
  final store = InMemoryEventStore();
  final _ids = <String>{};
  final _conflicts = <String, bool>{};
  DateTime? _earliest;
  List<EventEnvelope> _domainOrder = const [];
  List<EventEnvelope> get domainOrder => _domainOrder;
  Map<String, bool> get conflicts => Map.unmodifiable(_conflicts);

  Outcome apply(EventEnvelope event) {
    final policy = authorizePersistence(event.sensitivity);
    if (!policy.isAllowed)
      return (actual: 'rejected', reason: policy.reasonCode);
    if (!_supportedTypes.contains(event.eventType)) {
      return (actual: 'not_run', reason: 'unsupported_event_type');
    }
    // Let the store distinguish identical duplicates from changed content.
    if (!_ids.contains(event.eventId)) {
      final reason = _denial(store, event);
      if (reason != null) return (actual: 'rejected', reason: reason);
    }
    final scope = event.payload['effective_scope'];
    final plan = scope is String && scope.startsWith('plan:')
        ? scope.substring(5)
        : null;
    final before = plan == null ? null : store.readProjection('plan', plan);
    final result = store.appendTransaction([event]);
    if (!result.committed)
      return (actual: 'rejected', reason: result.reasonCode);
    if (result.duplicateEventIds.isNotEmpty) {
      return (actual: 'ignored_duplicate', reason: 'DUPLICATE_EVENT_ID');
    }
    _ids.add(event.eventId);
    if (plan != null &&
        event.eventType == EventTypes.constraintRecorded &&
        event.payload['rule'] == 'synthetic_plan_incompatibility' &&
        _overlapsApproval(event, plan)) {
      // This is a validation result. Do not change the stored audit order
      // or manufacture a resolution, approval, or historical plan state.
      _conflicts['plan:$plan'] = before != store.readProjection('plan', plan);
      if (_earliest == null || event.occurredAt.isBefore(_earliest!)) {
        _earliest = event.occurredAt;
      }
      return (
        actual: 'conflict',
        reason: 'LATE_CONSTRAINT_INVALIDATES_HISTORICAL_APPROVAL'
      );
    }
    return (actual: 'applied', reason: null);
  }

  // Check the plan as it stood at a later task completion, not merely
  // today's plan. A different plan or a timely constraint is not a conflict.
  bool _overlapsApproval(EventEnvelope constraint, String plan) {
    final history = store.readEvents().toList()
      ..sort((a, b) {
        final order = a.event.occurredAt.compareTo(b.event.occurredAt);
        return order == 0 ? a.sequence.compareTo(b.sequence) : order;
      });
    final timeline = InMemoryEventStore();
    var conflict = false;
    for (final entry in history) {
      final e = entry.event;
      if (!timeline.appendTransaction([e]).committed) {
        throw const FormatException('cannot replay domain order');
      }
      if (e.eventType != EventTypes.taskCompleted ||
          !e.occurredAt.isAfter(constraint.occurredAt) ||
          !e.recordedAt.isBefore(constraint.recordedAt)) continue;
      final task =
          timeline.readProjection('task', e.subjectRefs.first.id.value);
      if (task?.attributes['plan_ref'] == 'plan:$plan' &&
          timeline.readProjection('plan', plan)?.state ==
              PlanState.active.name) {
        conflict = true;
      }
    }
    _domainOrder =
        List.unmodifiable(timeline.readEvents().map((item) => item.event));
    return conflict;
  }

  /// Only project facts the store or this replay can actually observe.
  /// Unimplemented paths never compare equal to an expected null.
  Object? projection(String path, int setupCount) {
    final fields = path.split('/');
    if (fields.first != '') return unsupported;
    switch (fields.skip(1).toList()) {
      case ['audit', 'event_ids']:
        return store
            .readEvents(afterSequence: setupCount)
            .map((e) => e.event.eventId)
            .toList();
      case ['reprojection', 'earliest_occurred_at']:
        return _earliest?.toUtc().toIso8601String().replaceFirst('.000Z', 'Z');
      case ['conflicts', final scope, 'status']:
        return _conflicts.containsKey(scope) ? 'unresolved' : null;
      case ['conflicts', final scope, 'current_pointer_changed']:
        return _conflicts[scope];
      case ['observations', final id]:
        return store.readProjection('observation', id);
      case ['sources', final id, 'availability']:
        return store.readProjection('source', id)?.state;
      case ['tombstones', final id, 'contains_content_hash']:
        return store
            .readProjection('tombstone', id)
            ?.attributes['contains_content_hash'];
      case ['claims', final id, 'current_revision']:
        final claim = store.readProjection('claim', id);
        return claim?.state == ClaimState.confirmed.name
            ? claim?.attributes['revision']
            : null;
      case ['claims', final id, 'revisions', final rev, 'status']:
        final claim = store.readProjection('claim', id);
        if (claim?.attributes['revision']?.toString() != rev)
          return unsupported;
        return claim?.state;
      case [final group, final id, 'status']
          when const {'plans', 'tasks', 'consents', 'deletions', 'reviews'}
              .contains(group):
        return store
            .readProjection(group.substring(0, group.length - 1), id)
            ?.state;
      default:
        return unsupported;
    }
  }

  static const unsupported = Object();
}
