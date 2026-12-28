# SPDX-License-Identifier: GPL-3.0-or-later
cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(carrier C)
target_include_directories(app PRIVATE ../core)
target_sources(app PRIVATE src/main.c ../core/flash.c ../core/link.c
               ../core/sha256.c ../core/store.c ../core/wire.c)
