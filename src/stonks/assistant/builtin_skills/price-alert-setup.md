---
name: price-alert-setup
description: Set up price alerts for tickers you name.
argument-hint: "<tickers> <levels>"
arguments:
  - name: tickers
    description: The tickers, separated by commas, for example AAPL.US.
    required: true
  - name: levels
    description: The price level for each alert.
    required: true
allowed-tools: [search_instruments, get_bars, create_price_alert, list_price_alerts]
metadata:
  owner: stonks
  version: 1
---

Resolve each ticker with search_instruments first. Read the last price.
Create one alert per level the person gives. Never invent levels.
