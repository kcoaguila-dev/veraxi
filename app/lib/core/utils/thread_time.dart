/// Shared timestamp parsing, relative age formatting, and time-bucket grouping
/// for sidebar thread lists in both Chat and Code modes.

enum ThreadTimeBucket {
  pinned,
  today,
  yesterday,
  previous7Days,
  previous30Days,
  month,
  older,
}

/// A named section of sidebar threads sharing the same time bucket.
class ThreadTimeGroup {
  final String label;
  final ThreadTimeBucket bucket;
  final List<Map<String, dynamic>> threads;

  const ThreadTimeGroup({
    required this.label,
    required this.bucket,
    required this.threads,
  });
}

const _timestampKeys = ['updated_at', 'timestamp', 'created_at', '_timestamp'];

const _fullMonths = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

const _shortMonths = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

/// Parses a thread's activity timestamp from common payload keys
/// (`updated_at`, `timestamp`, `created_at`, `_timestamp`) as epoch seconds,
/// epoch milliseconds, or ISO-8601 strings. Returns local [DateTime] or null.
DateTime? parseThreadActivityTime(Map<String, dynamic> thread) {
  for (final key in _timestampKeys) {
    final parsed = _parseRawTimestamp(thread[key]);
    if (parsed != null) return parsed;
  }
  return null;
}

DateTime? _parseRawTimestamp(dynamic raw) {
  if (raw is num && raw > 0) {
    return _fromEpoch(raw);
  }
  if (raw is String && raw.isNotEmpty) {
    final epoch = num.tryParse(raw);
    if (epoch != null && epoch > 0) {
      return _fromEpoch(epoch);
    }
    return DateTime.tryParse(raw)?.toLocal();
  }
  return null;
}

DateTime _fromEpoch(num value) {
  final ms = value > 1e12 ? value.toInt() : (value * 1000).round();
  return DateTime.fromMillisecondsSinceEpoch(ms);
}

/// Classifies [time] into its [ThreadTimeBucket] relative to [now].
ThreadTimeBucket classifyThreadTimeBucket(
  DateTime? time, {
  bool isPinned = false,
  DateTime? now,
}) {
  if (isPinned) return ThreadTimeBucket.pinned;
  if (time == null) return ThreadTimeBucket.older;

  final current = now ?? DateTime.now();
  final today = DateTime(current.year, current.month, current.day);
  final local = time.toLocal();
  final day = DateTime(local.year, local.month, local.day);
  final dayDiff = today.difference(day).inDays;

  if (dayDiff <= 0) return ThreadTimeBucket.today;
  if (dayDiff == 1) return ThreadTimeBucket.yesterday;
  if (dayDiff <= 7) return ThreadTimeBucket.previous7Days;
  if (dayDiff <= 30) return ThreadTimeBucket.previous30Days;
  return ThreadTimeBucket.month;
}

/// Returns the display header label for [time] (e.g. `Today`, `Previous 7 days`,
/// `October 2026`, or `Older`).
String threadTimeBucketLabel(
  DateTime? time, {
  bool isPinned = false,
  DateTime? now,
}) {
  final bucket = classifyThreadTimeBucket(time, isPinned: isPinned, now: now);
  switch (bucket) {
    case ThreadTimeBucket.pinned:
      return 'Pinned';
    case ThreadTimeBucket.today:
      return 'Today';
    case ThreadTimeBucket.yesterday:
      return 'Yesterday';
    case ThreadTimeBucket.previous7Days:
      return 'Previous 7 days';
    case ThreadTimeBucket.previous30Days:
      return 'Previous 30 days';
    case ThreadTimeBucket.month:
      final local = time!.toLocal();
      return '${_fullMonths[local.month - 1]} ${local.year}';
    case ThreadTimeBucket.older:
      return 'Older';
  }
}

/// Groups [threads] into ordered [ThreadTimeGroup] sections:
/// `Pinned` first, then `Today`, `Yesterday`, `Previous 7 days`,
/// `Previous 30 days`, chronological `Month Year` sections, and `Older` last.
List<ThreadTimeGroup> groupThreadsByTime(
  List<Map<String, dynamic>> threads, {
  DateTime? now,
}) {
  final current = now ?? DateTime.now();
  final buckets = <String, _MutableThreadGroup>{};

  for (final thread in threads) {
    final isPinned = thread['is_pinned'] == true;
    final time = parseThreadActivityTime(thread);
    final bucket = classifyThreadTimeBucket(
      time,
      isPinned: isPinned,
      now: current,
    );
    final label = threadTimeBucketLabel(
      time,
      isPinned: isPinned,
      now: current,
    );
    final existing = buckets[label];
    if (existing != null) {
      existing.threads.add(thread);
    } else {
      buckets[label] = _MutableThreadGroup(
        label: label,
        bucket: bucket,
        sortKey: _groupSortKey(bucket, time),
        threads: [thread],
      );
    }
  }

  final sorted = buckets.values.toList()
    ..sort((a, b) => a.sortKey.compareTo(b.sortKey));

  return sorted
      .map(
        (g) => ThreadTimeGroup(
          label: g.label,
          bucket: g.bucket,
          threads: g.threads,
        ),
      )
      .toList();
}

int _groupSortKey(ThreadTimeBucket bucket, DateTime? time) {
  switch (bucket) {
    case ThreadTimeBucket.pinned:
      return -1000000;
    case ThreadTimeBucket.today:
      return -900000;
    case ThreadTimeBucket.yesterday:
      return -800000;
    case ThreadTimeBucket.previous7Days:
      return -700000;
    case ThreadTimeBucket.previous30Days:
      return -600000;
    case ThreadTimeBucket.month:
      final local = time!.toLocal();
      return -(local.year * 12 + local.month);
    case ThreadTimeBucket.older:
      return 1000000;
  }
}

class _MutableThreadGroup {
  final String label;
  final ThreadTimeBucket bucket;
  final int sortKey;
  final List<Map<String, dynamic>> threads;

  _MutableThreadGroup({
    required this.label,
    required this.bucket,
    required this.sortKey,
    required this.threads,
  });
}

/// Compact relative age (`now`, `15m`, `3h`, `2d`, `3mo`, `1y`) without `ago`.
String compactAge(DateTime timestamp, {DateTime? now}) {
  final current = now ?? DateTime.now();
  final age = current.difference(timestamp.toLocal());
  if (age.isNegative || age.inMinutes < 1) return 'now';
  if (age.inHours < 1) return '${age.inMinutes}m';
  if (age.inDays < 1) return '${age.inHours}h';
  if (age.inDays < 30) return '${age.inDays}d';
  if (age.inDays < 365) return '${age.inDays ~/ 30}mo';
  return '${age.inDays ~/ 365}y';
}

/// Returns [compactAge] for a thread map, or empty string if no timestamp exists.
String compactThreadAge(Map<String, dynamic> thread, {DateTime? now}) {
  final time = parseThreadActivityTime(thread);
  if (time == null) return '';
  return compactAge(time, now: now);
}

/// Formats [timestamp] for hover tooltips, e.g. `Dec 3, 2026 · 07:05`.
String formatAbsoluteThreadTime(DateTime timestamp) {
  final local = timestamp.toLocal();
  final month = _shortMonths[local.month - 1];
  final hh = local.hour.toString().padLeft(2, '0');
  final mm = local.minute.toString().padLeft(2, '0');
  return '$month ${local.day}, ${local.year} · $hh:$mm';
}
