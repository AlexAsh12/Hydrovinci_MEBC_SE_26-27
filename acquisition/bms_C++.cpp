// 1. Bibliothèques standard C / C++
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <cstdint>

// 2. Pilotes natifs ESP-IDF et FreeRTOS (gérés automatiquement par PlatformIO)
extern "C" {
    #include "freertos/FreeRTOS.h"
    #include "freertos/task.h"
    #include "driver/uart.h"
    #include "driver/gpio.h"
    #include "esp_log.h"
}

// Configuration matérielle UART2 (RS485 BMS)
#define UART_BMS        UART_NUM_2
#define PIN_TX_BMS      GPIO_NUM_17
#define PIN_RX_BMS      GPIO_NUM_16
#define PIN_DE_RE       GPIO_NUM_4
#define NOMINAL_CAP_AH  100.0f

static const char* TAG = "PASSERELLE_BMS";

struct DonneesBMS {
    uint8_t id;
    uint8_t numCells;
    float cells[24];
    uint8_t numTemps;
    float temps[8];
    float voltage;
    float currentA;
    float capacityAh;
    float soc;
    bool connecte;
    bool alerteCritique;
};

uint32_t hexToInt(const char* str, uint8_t len) {
    char buf[9] = {0};
    if (len > 8) len = 8;
    std::memcpy(buf, str, len);
    return static_cast<uint32_t>(std::strtoul(buf, nullptr, 16));
}

bool decode_xdz_frame(const char* rawFrame, DonneesBMS* out) {
    const char* start = std::strchr(rawFrame, '~');
    if (!start) return false;
    start++;

    size_t len = std::strlen(start);
    if (len < 24) return false;

    out->numCells = static_cast<uint8_t>(hexToInt(&start[16], 2));
    if (out->numCells == 0 || out->numCells > 24) return false;

    size_t ptr = 18;
    float vMin = 99.0f, vMax = 0.0f;

    for (uint8_t i = 0; i < out->numCells; i++) {
        if (ptr + 4 > len) return false;
        float vCell = hexToInt(&start[ptr], 4) / 1000.0f;
        out->cells[i] = vCell;
        if (vCell < vMin) vMin = vCell;
        if (vCell > vMax) vMax = vCell;
        ptr += 4;
    }

    if (ptr + 2 > len) return false;
    out->numTemps = static_cast<uint8_t>(hexToInt(&start[ptr], 2));
    if (out->numTemps > 8) return false;
    ptr += 2;

    for (uint8_t i = 0; i < out->numTemps; i++) {
        if (ptr + 4 > len) return false;
        int32_t tRaw = static_cast<int32_t>(hexToInt(&start[ptr], 4));
        out->temps[i] = (tRaw - 2731) / 10.0f;
        ptr += 4;
    }

    if (ptr + 12 > len) return false;
    int16_t currRaw = static_cast<int16_t>(hexToInt(&start[ptr], 4));
    out->currentA = currRaw / 100.0f;
    ptr += 4;

    out->voltage = hexToInt(&start[ptr], 4) / 1000.0f;
    ptr += 4;
    out->capacityAh = (hexToInt(&start[ptr], 4) * 10) / 1000.0f;
    out->soc = (out->capacityAh / NOMINAL_CAP_AH) * 100.0f;

    float deltaMv = (vMax - vMin) * 1000.0f;
    out->alerteCritique = (deltaMv > 100.0f || vMin < 3.0f);
    out->connecte = true;

    return true;
}

void init_rs485() {
    uart_config_t uart_config = {
        .baud_rate = 9600,
        .data_bits = UART_DATA_8_BITS,
        .parity    = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .rx_flow_ctrl_thresh = 0,
        .source_clk = UART_SCLK_DEFAULT,
    };

    ESP_ERROR_CHECK(uart_driver_install(UART_BMS, 512, 0, 0, nullptr, 0));
    ESP_ERROR_CHECK(uart_param_config(UART_BMS, &uart_config));
    ESP_ERROR_CHECK(uart_set_pin(UART_BMS, PIN_TX_BMS, PIN_RX_BMS, PIN_DE_RE, UART_PIN_NO_CHANGE));
    ESP_ERROR_CHECK(uart_set_mode(UART_BMS, UART_MODE_RS485_HALF_DUPLEX));
}

void tache_passerelle_bms(void *pvParameters) {
    const char* reqBMS1 = "~01014642E00201FD36\r";
    char rxBuffer[256];
    DonneesBMS bms1 = {};
    bms1.id = 1;

    while (true) {
        uart_flush_input(UART_BMS);
        uart_write_bytes(UART_BMS, reqBMS1, std::strlen(reqBMS1));

        int rxLen = uart_read_bytes(UART_BMS, reinterpret_cast<uint8_t*>(rxBuffer), sizeof(rxBuffer) - 1, pdMS_TO_TICKS(120));

        if (rxLen > 0) {
            rxBuffer[rxLen] = '\0';
            if (!decode_xdz_frame(rxBuffer, &bms1)) {
                bms1.connecte = false;
            }
        } else {
            bms1.connecte = false;
        }

        // Envoi JSON sur l'USB/UART0 vers le Raspberry Pi Zero
        std::printf("{\"id\":%d,\"conn\":%d,\"v\":%.2f,\"i\":%.2f,\"soc\":%.1f,\"alert\":%d}\n",
                    bms1.id, bms1.connecte, bms1.voltage, bms1.currentA, bms1.soc, bms1.alerteCritique);

        vTaskDelay(pdMS_TO_TICKS(150));
    }
}

// Point d'entrée obligatoire avec extern "C" pour PlatformIO + ESP-IDF
extern "C" void app_main(void) {
    ESP_LOGI(TAG, "Démarrage de la passerelle BMS RS485...");
    init_rs485();
    xTaskCreatePinnedToCore(tache_passerelle_bms, "BMS_Task", 4096, nullptr, 5, nullptr, 1);
}