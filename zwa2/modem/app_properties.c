// SPDX-License-Identifier: Apache-2.0
// Application properties for the Gecko bootloader and the GBL tooling.
//
// Own definition instead of the SDK component `bootloader_app_properties`, which pulls in
// MSLA-licensed headers. The layout follows the documented binary format of the Gecko
// bootloader application properties (structure version 1.2): magic, struct version,
// signature type and location, application data (type, version, capabilities, product ID),
// certificate pointer, long token section pointer, decryption key.
//
// The startup code references `sl_app_properties` from the vector table (weak alias when the
// SDK component is absent); this strong definition replaces that alias.
#include <stdint.h>

typedef struct {
  uint8_t magic[16];
  uint32_t struct_version;
  uint32_t signature_type;
  uint32_t signature_location;
  uint32_t app_type;
  uint32_t app_version;
  uint32_t app_capabilities;
  uint8_t product_id[16];
  const void *cert;
  const uint8_t *long_token_section;
  uint8_t decrypt_key[16];
} enet_app_properties_t;

// 80 bytes on the 32-bit target (host tools with 64-bit pointers are exempt)
_Static_assert(sizeof(void *) != 4 || sizeof(enet_app_properties_t) == 80,
               "application properties must be 80 bytes");

#define ENET_APP_PROPERTIES_VERSION  0x00000201u  // major 1, minor 2
#define ENET_APP_SIGNATURE_NONE      0u
#define ENET_APP_TYPE_MCU            (1u << 4)
#define ENET_APP_VERSION             0x00000100u  // modem firmware 0.1.0 (major << 16 | minor << 8 | patch)

__attribute__((used))
const enet_app_properties_t sl_app_properties = {
  .magic = { 0x13, 0xb7, 0x79, 0xfa, 0xc9, 0x25, 0xdd, 0xb7,
             0xad, 0xf3, 0xcf, 0xe0, 0xf1, 0xb6, 0x14, 0xb8 },
  .struct_version = ENET_APP_PROPERTIES_VERSION,
  .signature_type = ENET_APP_SIGNATURE_NONE,
  .signature_location = 0xFFFFFFFFu,
  .app_type = ENET_APP_TYPE_MCU,
  .app_version = ENET_APP_VERSION,
  .app_capabilities = 0,
  .product_id = { 0 },
  .cert = 0,
  .long_token_section = 0,
  .decrypt_key = { 0 },
};
