#!/bin/zsh
# Builds the stylesheet for the web MIS (Tailwind CSS 3.4, MIT). Run after changing classes in pages or scripts.
cd "$(dirname "$0")" && npx --yes tailwindcss@3.4.16 -c tailwind.config.js -i input.css -o ../web/assets/tailwind.css --minify
