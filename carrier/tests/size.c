// SPDX-License-Identifier: GPL-3.0-or-later
#include "carrier.h"
#include <stdio.h>
int main(void)
{
    printf("capacity %d store %zu link %zu join %zu total %zu flash %u\n",
           DN_CAP,sizeof(dn_store),sizeof(dn_link),sizeof(dn_joiner),
           sizeof(dn_store)+sizeof(dn_link)+sizeof(dn_joiner),DN_FLASH);
}
