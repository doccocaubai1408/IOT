#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// ================= UART STM32 =================
#define RXD2 16
#define TXD2 17

String stmLine = "";

float temperature = 0.0;
float humidity = 0.0;
int gasPercent = 0;

bool hasValidData = false;
bool newSensorData = false;

// ================= CẤU HÌNH NODE =================
const char* NODE_ID = "4";
const char* REAL_CLUSTER_ID = "4.1";

// ================= WiFi =================
const char* ssid = "ThoMap";
const char* password = "khang123";

// ================= MQTT =================
const char* mqtt_server = "192.168.0.106";
const int mqtt_port = 1883;

String mqtt_topic_up;
String mqtt_topic_down;

WiFiClient espClient;
PubSubClient client(espClient);

unsigned long lastPublishTime = 0;
const unsigned long publishInterval = 3000;

// ================= LED COMMAND STORE =================
const int MAX_LED_CODES = 20;
String activeLedCodes[MAX_LED_CODES];
int activeLedCount = 0;

// ================= Parse dữ liệu từ STM32 =================
void parseSensorData(String data) {
  data.trim();

  float t, h;
  int g;

  int count = sscanf(data.c_str(), "%f,%f,%d", &t, &h, &g);

  if (count == 3) {
    temperature = t;
    humidity = h;
    gasPercent = g;

    hasValidData = true;
    newSensorData = true;

    Serial.println("----- DATA FROM STM32 -----");
    Serial.print("Node ID    : "); Serial.println(NODE_ID);
    Serial.print("Cluster ID : "); Serial.println(REAL_CLUSTER_ID);
    Serial.print("Temperature: "); Serial.print(temperature); Serial.println(" C");
    Serial.print("Humidity   : "); Serial.print(humidity); Serial.println(" %");
    Serial.print("Gas        : "); Serial.print(gasPercent); Serial.println(" %");
    Serial.println("---------------------------");
  } else {
    Serial.print("STM32 RAW: ");
    Serial.println(data);
  }
}

void handleSTM32Line(String line) {
  line.trim();
  if (line.length() == 0) return;

  // Giu them de debug neu STM32 co tra xac nhan
  if (line.startsWith("LED OK:")) {
    Serial.print("Xac nhan tu STM32: ");
    Serial.println(line);
    return;
  }

  parseSensorData(line);
}

// ================= WiFi =================
void setup_wifi() {
  delay(100);
  Serial.println();
  Serial.print("Dang ket noi WiFi: ");
  Serial.println(ssid);

  WiFi.begin(ssid, password);

  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println();
  Serial.println("WiFi da ket noi");
  Serial.print("IP ESP32: ");
  Serial.println(WiFi.localIP());
}

// ================= LED command =================
void clearLedCommands() {
  activeLedCount = 0;
  for (int i = 0; i < MAX_LED_CODES; i++) {
    activeLedCodes[i] = "";
  }
}

// Tao chuoi dung format cu: "1a,1c,1f"
String buildLedCommandString() {
  if (activeLedCount == 0) {
    return "OFF";
  }

  String cmd = "";

  for (int i = 0; i < activeLedCount; i++) {
    String led = activeLedCodes[i];
    led.trim();

    if (led.length() == 0) continue;

    if (cmd.length() > 0) cmd += ",";
    cmd += led;
  }

  if (cmd.length() == 0) {
    return "OFF";
  }

  return cmd;
}

// Gui xuong STM32 dung format cu, KHONG them prefix
void sendLedCommandToSTM32() {
  String cmd = buildLedCommandString();

  if (cmd.length() == 0) {
    Serial.println("Khong gui lenh LED xuong STM32 vi danh sach rong");
    return;
  }

  Serial1.print(cmd);
  Serial1.print("\r\n");

  Serial.print("Da gui lenh LED xuong STM32: ");
  Serial.println(cmd);
}

void applyLedCommand() {
  Serial.println("----- LED COMMAND -----");
  Serial.print("Node ID: ");
  Serial.println(NODE_ID);

  if (activeLedCount == 0) {
    Serial.println("Khong co LED nao dang sang -> gui OFF");
  } else {
    Serial.print("LED dang sang: ");
    for (int i = 0; i < activeLedCount; i++) {
      Serial.print(activeLedCodes[i]);
      if (i < activeLedCount - 1) Serial.print(", ");
    }
    Serial.println();
  }

  sendLedCommandToSTM32();
  Serial.println("-----------------------");
}

// ================= MQTT callback =================
void mqttCallback(char* topic, byte* payload, unsigned int length) {
  String topicStr = String(topic);

  String msg = "";
  for (unsigned int i = 0; i < length; i++) {
    msg += (char)payload[i];
  }

  Serial.println("----- MQTT RECEIVE -----");
  Serial.print("Topic   : ");
  Serial.println(topicStr);
  Serial.print("Payload : ");
  Serial.println(msg);

  if (topicStr == mqtt_topic_down) {
    StaticJsonDocument<512> doc;
    DeserializationError err = deserializeJson(doc, msg);

    if (err) {
      Serial.print("JSON parse fail: ");
      Serial.println(err.c_str());
      Serial.println("------------------------");
      return;
    }

    const char* node_id = doc["node_id"] | "";
    JsonArray arr = doc["active_leds"].as<JsonArray>();

    if (String(node_id) != String(NODE_ID)) {
      Serial.println("Node ID khong khop -> bo qua");
      Serial.println("------------------------");
      return;
    }

    clearLedCommands();

    for (JsonVariant v : arr) {
      if (activeLedCount >= MAX_LED_CODES) break;

      const char* ledCode = v | "";
      String ledStr = String(ledCode);
      ledStr.trim();

      if (ledStr.length() > 0) {
        activeLedCodes[activeLedCount++] = ledStr;
      }
    }

    applyLedCommand();
  }

  Serial.println("------------------------");
}

// ================= MQTT reconnect =================
void reconnect() {
  while (!client.connected()) {
    Serial.print("Dang ket noi MQTT... ");

    String clientId = "node" + String(NODE_ID) + "_" + String(random(0xffff), HEX);

    if (client.connect(clientId.c_str())) {
      Serial.println("thanh cong");
      Serial.print("MQTT topic up   : ");
      Serial.println(mqtt_topic_up);
      Serial.print("MQTT topic down : ");
      Serial.println(mqtt_topic_down);

      bool subOk = client.subscribe(mqtt_topic_down.c_str());
      Serial.print("Subscribe down  : ");
      Serial.println(subOk ? "OK" : "FAIL");
    } else {
      Serial.print("that bai, rc=");
      Serial.print(client.state());
      Serial.println(" thu lai sau 2 giay");
      delay(2000);
    }
  }
}

// ================= Publish MQTT =================
void publishSensorData() {
  StaticJsonDocument<256> doc;

  doc["node_id"] = NODE_ID;
  doc["cluster_id"] = REAL_CLUSTER_ID;
  doc["temp"] = temperature;
  doc["hum"] = humidity;
  doc["gas"] = gasPercent;

  char buffer[256];
  serializeJson(doc, buffer);

  bool ok = client.publish(mqtt_topic_up.c_str(), buffer);

  Serial.println("----- MQTT PUBLISH -----");
  Serial.print("Topic   : ");
  Serial.println(mqtt_topic_up);
  Serial.print("Payload : ");
  Serial.println(buffer);
  Serial.print("Status  : ");
  Serial.println(ok ? "OK" : "FAIL");
  Serial.println("------------------------");
}

// ================= Setup =================
void setup() {
  Serial.begin(115200);
  Serial1.begin(115200, SERIAL_8N1, RXD2, TXD2);

  delay(1000);
  Serial.println();
  Serial.println("ESP32 READY");
  Serial.println("Che do: 1 node me -> gui du lieu cua cum x.1");
  Serial.print("NODE_ID        = "); Serial.println(NODE_ID);
  Serial.print("REAL_CLUSTER_ID= "); Serial.println(REAL_CLUSTER_ID);

  mqtt_topic_up = "iot/node" + String(NODE_ID) + "/up";
  mqtt_topic_down = "iot/node" + String(NODE_ID) + "/down";

  setup_wifi();

  client.setServer(mqtt_server, mqtt_port);
  client.setCallback(mqttCallback);
  randomSeed(micros());

  clearLedCommands();
}

// ================= Loop =================
void loop() {
  if (!client.connected()) {
    reconnect();
  }
  client.loop();

  // Doc du lieu UART tu STM32
  while (Serial1.available()) {
    char c = Serial1.read();

    if (c == '\n') {
      handleSTM32Line(stmLine);
      stmLine = "";
    } else if (c != '\r') {
      stmLine += c;
    }
  }

  // Co du lieu moi tu STM32 -> gui len ngay
  if (newSensorData) {
    publishSensorData();
    newSensorData = false;
    lastPublishTime = millis();
  }

  // Gui lai dinh ky de Pi luon co du lieu moi nhat
  // Neu chua co data STM32 thi van gui 0,0,0 de Pi thay node dang online
  if (millis() - lastPublishTime >= publishInterval) {
    publishSensorData();
    lastPublishTime = millis();
  }
}