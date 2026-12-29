import 'dart:async';

import 'package:mqtt_client/mqtt_client.dart';
import 'package:mqtt_client/mqtt_server_client.dart';

import 'config.dart';

/// The phone's connection to the broker (the phone acts as the wearable's gateway).
class MqttService {
  MqttServerClient? _client;
  StreamSubscription? _updates;

  bool get connected =>
      _client?.connectionStatus?.state == MqttConnectionState.connected;

  /// Connect to the broker at [kHost]:[kMqttPort], subscribe to [kTopic] at [qos],
  /// and pass the text of every message to [onText].
  Future<void> connect(MqttQos qos, void Function(String text) onText) async {
    await disconnect();

    final client = MqttServerClient(kHost, kClientId)..port = kMqttPort;
    client.setProtocolV311();
    client.keepAlivePeriod = 20;
    client.connectionMessage =
        MqttConnectMessage().withClientIdentifier(kClientId).startClean();

    await client.connect();
    if (client.connectionStatus?.state != MqttConnectionState.connected) {
      final status = client.connectionStatus;
      client.disconnect();
      throw Exception('MQTT connect failed: $status');
    }
    _client = client;
    _listen(onText); // listen before subscribing, so nothing early is missed

    // A sent SUBSCRIBE is not a confirmed one: wait for the broker's SUBACK.
    final subscribed = Completer<void>();
    client.onSubscribed = (topic) {
      if (topic == kTopic && !subscribed.isCompleted) subscribed.complete();
    };
    client.subscribe(kTopic, qos);
    await subscribed.future.timeout(const Duration(seconds: 5));
  }

  /// Provided: passes the text of every received PUBLISH to [onText].
  void _listen(void Function(String text) onText) {
    _updates = _client!.updates!.listen((batch) {
      for (final m in batch) {
        final msg = m.payload as MqttPublishMessage;
        onText(MqttPublishPayload.bytesToStringAsString(msg.payload.message));
      }
    });
  }

  Future<void> disconnect() async {
    await _updates?.cancel();
    _updates = null;
    _client?.disconnect();
    _client = null;
  }
}
