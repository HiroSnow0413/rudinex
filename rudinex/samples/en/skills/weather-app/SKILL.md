---
name: weather-app
description: "How to build a weather app (HTML, CSS and JS, uses the Open-Meteo API, no API key needed)"
metadata:
  icon: book-yellow
---
# How to build a weather app

## What to build
- A web app that shows the current temperature and weather, and the highs and lows for the next 7 days, for the city you choose.
- 3 files: weather/index.html, weather/style.css and weather/app.js.

## Weather data
- Use Open-Meteo (https://open-meteo.com/). No API key is needed.
- Example URL (Tokyo):
  https://api.open-meteo.com/v1/forecast?latitude=35.68&longitude=139.76&current=temperature_2m,weather_code&daily=temperature_2m_max,temperature_2m_min,weather_code&timezone=Asia%2FTokyo
- weather_code is a number, so turn it into words for the screen.
  0=clear, 1-3=sunny to cloudy, 45 and 48=fog, 51-67=rain, 71-77=snow, 80-82=showers, 85 and 86=snow showers, 95-99=thunderstorm

## Steps
1. Use list_files to check whether weather/ is already there.
2. index.html: make a select to choose the city (Tokyo, Osaka, Sapporo, Fukuoka, Naha) and a place to show the result.
3. app.js: call the URL above with fetch and show the result. If it fails, show "Could not get the weather."
4. style.css: give it a simple look that is easy to read.
5. At the end, say "Open weather/index.html in your browser."

## Note
- Do not start a server. Make it work by double-clicking the file to open it.
