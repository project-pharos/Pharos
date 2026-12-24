set(board_parts "")
if(CONFIG_IDF_TARGET_ESP32S3)
  set(board_parts ch390 esp_tinyusb esp_driver_spi)
endif()
idf_component_register(SRCS main.c config.c net.c bridge.c web.c radio.c usb.c
                       PRIV_REQUIRES nvs_flash esp_wifi esp_eth esp_netif esp_event esp_http_server app_update
                                     esp_driver_uart esp_driver_gpio esp_driver_ledc mbedtls lwip esp_app_format esp_timer bootloader_support
                                     ${board_parts}
                       EMBED_TXTFILES page.html)
