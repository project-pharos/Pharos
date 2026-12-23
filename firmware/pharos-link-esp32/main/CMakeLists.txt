idf_component_register(SRCS main.c config.c net.c bridge.c web.c radio.c
                       PRIV_REQUIRES nvs_flash esp_wifi esp_eth esp_netif esp_event esp_http_server app_update
                                     esp_driver_uart esp_driver_gpio esp_driver_ledc mbedtls lwip esp_app_format esp_timer bootloader_support
                       EMBED_TXTFILES page.html)
