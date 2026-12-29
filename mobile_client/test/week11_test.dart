import 'package:flutter_test/flutter_test.dart';
import 'package:mobile_client/week11/edge_rule.dart';
import 'package:mobile_client/week11/reading.dart';
import 'package:mobile_client/week11/run_stats.dart';

Reading r(int seq, {int hr = 72, int tMs = 1000}) =>
    Reading(seq: seq, tMs: tMs, hr: hr, acc: 9.81);

void main() {
  test('stats: a repeated seq is a duplicate and adds no latency', () {
    final s = RunStats();
    expect(s.record(r(0), 1005), isTrue);
    expect(s.record(r(2), 1010), isTrue);
    expect(s.record(r(2), 1500), isFalse);
    expect(s.unique, 2);
    expect(s.duplicates, 1);
    expect(s.missingSoFar, 1);
    expect(s.latenciesMs, [5, 10]);
  });

  test('edge rule: one alert per episode, after three readings in a row', () {
    final rule = HeartRateRule();
    final hrs = [130, 130, 72, 120, 121, 130, 140, 150, 90, 130, 130, 130];
    final fired = [
      for (var i = 0; i < hrs.length; i++)
        if (rule.check(r(i, hr: hrs[i]))) i
    ];
    expect(fired, [6, 11]);
  });
}
