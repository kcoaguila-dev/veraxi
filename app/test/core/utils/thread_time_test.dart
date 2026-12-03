import 'package:flutter_test/flutter_test.dart';
import 'package:veraxi_app/core/utils/thread_time.dart';

void main() {
  final now = DateTime(2026, 12, 3, 14, 30);

  group('parseThreadActivityTime', () {
    test('parses epoch seconds and milliseconds', () {
      final secEpoch =
          DateTime(2026, 12, 3, 10, 0).millisecondsSinceEpoch / 1000.0;
      final msEpoch = DateTime(2026, 12, 2, 10, 0).millisecondsSinceEpoch;

      expect(
        parseThreadActivityTime({'updated_at': secEpoch}),
        DateTime(2026, 12, 3, 10, 0),
      );
      expect(
        parseThreadActivityTime({'updated_at': msEpoch}),
        DateTime(2026, 12, 2, 10, 0),
      );
    });

    test('parses ISO string and falls back across timestamp keys', () {
      final parsed = parseThreadActivityTime({
        'updated_at': null,
        'created_at': '2026-12-01T09:15:00',
      });
      expect(parsed, DateTime(2026, 12, 1, 9, 15));
    });

    test('returns null when missing or invalid', () {
      expect(parseThreadActivityTime({}), isNull);
      expect(parseThreadActivityTime({'updated_at': 0}), isNull);
      expect(parseThreadActivityTime({'updated_at': 'not-a-date'}), isNull);
    });
  });

  group('threadTimeBucketLabel', () {
    test('assigns Pinned, Today, Yesterday, 7d, 30d, Month Year, Older', () {
      expect(
        threadTimeBucketLabel(
          DateTime(2026, 10, 1),
          isPinned: true,
          now: now,
        ),
        'Pinned',
      );
      expect(
        threadTimeBucketLabel(DateTime(2026, 12, 3, 0, 5), now: now),
        'Today',
      );
      expect(
        threadTimeBucketLabel(DateTime(2026, 12, 2, 23, 55), now: now),
        'Yesterday',
      );
      expect(
        threadTimeBucketLabel(DateTime(2026, 11, 26, 12, 0), now: now),
        'Previous 7 days',
      );
      expect(
        threadTimeBucketLabel(DateTime(2026, 11, 25, 12, 0), now: now),
        'Previous 30 days',
      );
      expect(
        threadTimeBucketLabel(DateTime(2026, 10, 15, 12, 0), now: now),
        'October 2026',
      );
      expect(threadTimeBucketLabel(null, now: now), 'Older');
    });
  });

  group('groupThreadsByTime', () {
    test('orders Pinned first, then chronological buckets, then Older', () {
      double epoch(DateTime dt) => dt.millisecondsSinceEpoch / 1000.0;

      final threads = [
        {'thread_id': 'old', 'title': 'No date'},
        {
          'thread_id': 'oct',
          'title': 'October chat',
          'updated_at': epoch(DateTime(2026, 10, 5)),
        },
        {
          'thread_id': 'pin',
          'title': 'Pinned chat',
          'is_pinned': true,
          'updated_at': epoch(DateTime(2026, 10, 1)),
        },
        {
          'thread_id': 'yest',
          'title': 'Yesterday chat',
          'updated_at': epoch(DateTime(2026, 12, 2, 18, 0)),
        },
        {
          'thread_id': 'tod',
          'title': 'Today chat',
          'updated_at': epoch(DateTime(2026, 12, 3, 12, 0)),
        },
      ];

      final groups = groupThreadsByTime(threads, now: now);
      expect(
        groups.map((g) => g.label).toList(),
        ['Pinned', 'Today', 'Yesterday', 'October 2026', 'Older'],
      );
      expect(groups[0].threads.single['thread_id'], 'pin');
      expect(groups[1].threads.single['thread_id'], 'tod');
      expect(groups[4].threads.single['thread_id'], 'old');
    });
  });

  group('compactAge', () {
    test('formats relative durations without ago suffix', () {
      expect(compactAge(DateTime(2026, 12, 3, 14, 30), now: now), 'now');
      expect(compactAge(DateTime(2026, 12, 3, 14, 15), now: now), '15m');
      expect(compactAge(DateTime(2026, 12, 3, 11, 30), now: now), '3h');
      expect(compactAge(DateTime(2026, 12, 1, 14, 30), now: now), '2d');
      expect(compactAge(DateTime(2026, 9, 1, 14, 30), now: now), '3mo');
      expect(compactAge(DateTime(2025, 11, 1, 14, 30), now: now), '1y');
    });
  });

  group('formatAbsoluteThreadTime', () {
    test('formats readable date and time for tooltips', () {
      expect(
        formatAbsoluteThreadTime(DateTime(2026, 12, 3, 7, 5)),
        'Dec 3, 2026 · 07:05',
      );
    });
  });
}
