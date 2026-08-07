"""
Bull Put Spread Bot — GUI Launcher
"""
# ── Self-update Bootstrap (nur im frozen .app) ────────────────────────────────
# Prüft ob eine heruntergeladene launcher.py in Application Support liegt und
# führt diese aus statt der eingebackenen Version. Ermöglicht UI-Updates via
# GitHub ohne Schreibzugriff auf das (ggf. schreibgeschützte) .app-Bundle.
import os as _os, sys as _sys
if getattr(_sys, 'frozen', False) and '--bootstrap' not in _sys.argv:
    if _sys.platform == "darwin":
        _b = _os.path.join(_os.path.expanduser("~"), "Library",
                           "Application Support", "BullPutSpreadBot")
    elif _sys.platform == "win32":
        _b = _os.path.join(_os.environ.get("APPDATA", _os.path.expanduser("~")),
                           "BullPutSpreadBot")
    else:
        _b = _os.path.join(_os.path.expanduser("~"), ".local",
                           "share", "BullPutSpreadBot")
    _custom = _os.path.join(_b, "launcher.py")
    if _os.path.exists(_custom):
        _sys.argv.append('--bootstrap')
        with open(_custom, encoding='utf-8') as _lf:
            exec(compile(_lf.read(), _custom, 'exec'),
                 {'__file__': _custom, '__name__': '__main__', '__spec__': None})
        raise SystemExit(0)
# ─────────────────────────────────────────────────────────────────────────────

import customtkinter as ctk
import threading
import asyncio
import queue as queue_module
import json
import socket
import ssl
import subprocess
import sys
import os
import platform
import shutil
import urllib.request
from datetime import datetime, timedelta


def _ssl_context():
    """SSL-Kontext mit certifi-Zertifikaten. Fallback: unverified (nie crashen)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl._create_unverified_context()  # noqa: S501
        return ctx

# ── Pfade ─────────────────────────────────────────────────────────────────────
# _BASE       = beschreibbares Verzeichnis (Application Support / Quellordner)
# _BUNDLE_BASE = schreibgeschützter Bundle-Inhalt (nur im frozen .app)
if getattr(sys, 'frozen', False):
    _exec_dir = os.path.dirname(sys.executable)
    _resources = os.path.join(os.path.dirname(_exec_dir), "Resources")
    _BUNDLE_BASE = _resources if os.path.isdir(_resources) else _exec_dir

    if sys.platform == "darwin":
        _BASE = os.path.join(os.path.expanduser("~"), "Library",
                             "Application Support", "BullPutSpreadBot")
    elif sys.platform == "win32":
        _BASE = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")),
                             "BullPutSpreadBot")
    else:
        _BASE = os.path.join(os.path.expanduser("~"), ".local",
                             "share", "BullPutSpreadBot")
    os.makedirs(_BASE, exist_ok=True)
else:
    _BUNDLE_BASE = os.path.dirname(os.path.abspath(__file__))
    _BASE = _BUNDLE_BASE

CONFIG_PATH = os.path.join(_BASE, "config.json")
BOT_PATH    = os.path.join(_BASE, "bot.py")

# Version: AppSupport (heruntergeladen) hat Vorrang vor Bundle-Version
_ver_as  = os.path.join(_BASE, "version.txt")
_ver_bnd = os.path.join(_BUNDLE_BASE, "version.txt")
VERSION_FILE = _ver_as if os.path.exists(_ver_as) else _ver_bnd

# ── Version & Update-URL ─────────────────────────────────────────────────────
# Ersetze DEIN_USERNAME und DEIN_REPO mit deinen GitHub-Daten.
# Das Repo muss öffentlich sein ODER du verwendest einen Personal Access Token.
VERSION         = open(VERSION_FILE).read().strip() if os.path.exists(VERSION_FILE) else "1.0.0"
UPDATE_BASE_URL = "https://raw.githubusercontent.com/xTheRichiNOT/bull-put-spread-bot/main"

# Alle Dateien die beim Auto-Update heruntergeladen werden (inkl. launcher.py)
UPDATE_FILES = ["bot.py", "launcher.py", "backtest.py", "shadow_analyze.py",
                "version.txt", "requirements.txt"]

# Changelog — pro Version eine Liste mit Änderungen (wird im Update-Dialog angezeigt)
CHANGELOG: dict[str, list[str]] = {
    "4.2.14": [
        "🐛  IB-Event-Handler (orderStatusEvent) wurde bei jedem Reconnect erneut per '+=' registriert statt ersetzt — nach N Reconnects feuerte der Fill-Handler N+1 mal, eine Wurzel doppelter History-Einträge. Neue zentrale _bind_ib_handlers() entfernt vor dem Binden erst alle alten Registrierungen.",
        "🐛  Der 24/7-Verbindungswächter synchronisierte nach einem Reconnect nur offene Orders, startete aber die Kurs-Streams (reqMktData) nicht neu — der Bot lief zwar wieder verbunden, bekam aber keine Kurse mehr und fror bis zum nächsten manuellen Neustart ein. Wächter ruft jetzt nach erfolgreichem Reconnect start_background_streaming() auf, wie es der Hauptzyklus bereits tat.",
    ],
    "4.2.13": [
        "🐛  Doppelter History-Eintrag bei Mehrfach-Fill-Events behoben: IBKR feuert orderStatusEvent teils mehrfach für denselben Fill — ein bereits als 'done' markierter Trade durchlief dadurch erneut die Exit-Zweige und wurde ein zweites Mal in die Trade-Historie geschrieben (Ursache des CMG-Duplikats vom 30.07., P&L doppelt gezählt)",
    ],
    "4.2.12": [
        "🐛  Zombie-Verbindung behoben: ib.isConnected() meldet nach einem Gateway-Restart oder Netzwerk-Abriss ohne sauberes FIN weiterhin True, obwohl IB keine Anfrage mehr beantwortet — Reconnect und Wächter prüften bisher nur dieses lokale Flag und taten nichts. Nur ein Bot-Neustart half.",
        "✨  Neue aktive Lebendprüfung (_ib_alive): fragt bei jedem Reconnect-Versuch und alle 30s im Wächter per reqCurrentTimeAsync (8s Timeout) wirklich bei IB nach. Bleibt die Antwort aus, wird der Socket hart getrennt (_force_disconnect) und sauber neu aufgebaut.",
    ],
    "4.2.11": [
        "🐛  Exit-Fill wird jetzt strukturell erkannt (BUY auf der BAG-Combo) statt nur über gespeicherte TP/SL-Order-IDs — ein Exit mit veralteten IDs (nach Neustart, Breakeven-Cancel+Neu) fiel sonst in den Entry-Zweig, überschrieb entry_per_share mit dem Exit-Preis und tauchte nicht in der Trade-Historie auf",
        "🐛  TP/SL-Nachziehen auf den echten Fill-Preis wird jetzt bis zu 3× im 20s-Abstand wiederholt, wenn die Bracket-Kinder kurz nach der Platzierung noch nicht sichtbar sind — bleibt es erfolglos, meldet sich der Bot jetzt LAUT statt stillschweigend nichts zu tun",
    ],
    "4.2.10": [
        "🐛  Broker-Reconcile führt den Kontraktsaldo jetzt PRO STRIKE statt über beide Legs summiert — eine frische Eröffnung (Short+Long) wurde sonst fälschlich als 'flat' erkannt und mit dem Eröffnungs-Credit als Phantom-Trade verbucht (z.B. PYPL +76 bei offener Position)",
        "🛡️  Schützt zusätzlich vor halben Roundtrips: liegt nur eine Seite im 7-Tage-Lookback (Entry älter), gilt der Strike als einseitig und wird übersprungen",
        "🛡️  trade_history.json wird bei einem Lesefehler (z.B. nach Hand-Edit) nie mehr überschrieben — Reconcile bricht sauber ab und meldet sich im Log statt die Datei leer neu zu schreiben",
    ],
    "4.2.9": [
        "🐛  Orphan-BAG-Storno gibt nach 3 erfolglosen Versuchen auf statt endlos im Minutentakt zu retryen (fremde clientId-Session lässt IB cancelOrder stillschweigend ins Leere laufen) — meldet sich einmal klar und schweigt danach",
    ],
    "4.2.8": [
        "🐛  Breakeven-Cancel+Neu räumt jetzt ALLE alten Combo-Orders eines Spread-Paars symbol-/conid-basiert weg — auch Duplikate aus früheren clientId-Sessions (Ursache des FTNT-Doppelbrackets)",
        "✨  Neuer 24/7 Verbindungs-Wächter prüft alle 30s die IB-Verbindung, unabhängig vom Scan-Zyklus",
        "✨  Täglicher Gateway-Auto-Restart wird an einer konfigurierbaren Uhrzeit erkannt und ruhig behandelt (kein Fehler-Log, automatischer Reconnect + State-Resync)",
        "⚙️  Gateway Auto-Restart-Zeit + Kulanzfenster jetzt in den Einstellungen editierbar",
    ],
    "4.2.7": [
        "🐛  Long-Strike wird jetzt wie der Short mit bis zu 4 Kandidaten gegen IB qualifiziert — nicht gelistete Strikes scheitern nicht mehr erst in place_order (z.B. AMZN 200P)",
        "✅  Nicht qualifizierbare Long-Strikes verwerfen das Signal sauber im Funnel statt als roter Abbruch",
        "⚡  Ask-Abfrage nutzt den bereits qualifizierten Long-Kontrakt wieder — eine IB-Anfrage weniger pro Signal",
    ],
    "4.2.6": [
        "🐛  Feste clientId (ib_client_id) statt zufällig — Modify-Rechte für eigene Orders bleiben über Neustarts hinweg erhalten",
        "🐛  Breakeven erkennt fremde clientId-Session (Error 103) und weicht auf Cancel+Neu-OCA aus statt zu scheitern",
    ],
    "4.2.5": [
        "✨  TP/SL werden nach dem Entry-Fill auf den echten avgFillPrice nachgezogen",
        "🐛  Bracket zielte bei Abweichung vom Ziel-Limit auf falschen %-Wert (z.B. TP fix statt +50%)",
    ],
    "4.2.4": [
        "🐛  Trades-Tab: Absturz bei Flex-Reconcile-Trades behoben (entry/exit_per_share war null)",
        "✅  Zeigt „–“ statt Crash wenn Einzelbein-Preise unbekannt sind (nur Netto-P&L von IB Flex)",
    ],
    "4.2.3": [
        "🐛  Spread-Bewertung nutzt jetzt Bid/Ask-Mitte statt Short-Ask minus Long-Bid",
        "🐛  Worst-Case-Bewertung meldete P&L bei weiten Quotes fälschlich stark negativ — Breakeven zündete nie",
        "✅  Breakeven-Check rekonstruiert Spread-Wert aus IB-Portfolio-P&L wenn keine Live-Quote verfügbar ist",
        "✨  Diagnose-Log bei fehlgeschlagener Contract-Qualifizierung (welches Bein, Expiry-Check)",
        "✨  Log-Suche im Dashboard: Live-Filter, Treffer-Zähler, ✕/Escape zum Zurücksetzen",
    ],
    "4.2.2": [
        "🐛  ComboLeg-Regression behoben: alle 4 Bags zurück auf BUY short / SELL long (Fable-5-Fix)",
        "🐛  Haupt-Entry, Post-Fill-OCA und Close-Pfad standen auf falscher SELL/BUY-Orientierung",
        "✅  Combo-Wert positiv → Netto-Limit kommt durch → kein Error 201 mehr",
    ],
    "4.2.1": [
        "🐛  Bracket zurück: Entry transmit=False, SL-Kind schaltet das Paket scharf → lmtPrice korrekt übertragen",
        "🐛  TP/SL wieder als parentId-Kinder — bis zum Fill nicht aktiv im Buch, kein Error 201",
    ],
    "4.2.0": [
        "🐛  Combo-Limit-Fix: NonGuaranteed='0' erzwingt garantiertes Routing — lmtPrice kommt nicht mehr als 0.00 an",
        "🐛  Error 201 (guaranteed-loss durch 0.00-Limit) damit endgültig behoben",
    ],
    "4.1.9": [
        "⚡  Quote-Retry beim Platzieren: bis zu 3× echten Bid/Ask anfragen bevor Modell-Fallback greift",
        "✅  Leere Optionsquote durch schlechten Tick führt nicht mehr sofort zum Abbruch",
        "⚙️  quote_retry_attempts (3) und quote_retry_gap_sec (2.0) in config.json einstellbar",
    ],
    "4.1.8": [
        "🐛  Error 201 final behoben: Entry steht allein (transmit=True), kein simultanes Bracket mehr",
        "🐛  TP/SL werden NACH dem Fill als OCA-Paar nachgeschoben — kein guaranteed-to-lose mehr",
        "🐛  _fatal_err_of: Race-Condition zwischen Cancelled-Event und Error-Event behoben",
    ],
    "4.1.7": [
        "🐛  Order-Sanity-Gate: stale/invertierte Quotes erzeugen keine 0.01-Order mehr",
        "🐛  Error 201 (guaranteed-to-lose) kann nicht mehr durch kaputte Quotes entstehen",
        "✅  Gate greift auf Paper UND Live — kein Sonderweg mehr für Paper-Konto",
    ],
    "4.1.6": [
        "✨  Trades-Tab: 'IB ↓' Button lädt Trade-Historie direkt von IB Flex — kein Bot-Neustart nötig",
        "✅  Flex-Daten haben Vorrang vor trade_history.json — IB ist die einzige Wahrheit",
        "✅  Lokale Intraday-Trades (noch nicht in Flex) werden automatisch ergänzt",
    ],
    "4.1.5": [
        "🐛  IV-Gate: iv_rank und iv_absmin sind jetzt getrennte Funnel-Töpfe — bessere Analyse warum Trades blockiert wurden",
        "✨  Funnel-Tab zeigt IV-Rank-Gate und IV-Abs-Minimum separat",
    ],
    "4.1.4": [
        "✨  Flex Token + Query-ID jetzt direkt in den Einstellungen eingebbar — kein config.json-Editieren mehr",
        "✨  Flex Reconcile an/aus per Toggle in der UI",
    ],
    "4.1.3": [
        "✨  IB Flex Web Service: volle Trade-Historie direkt von IB abrufen",
        "✅  Fehlende Trades (z.B. NFLX) werden automatisch in trade_history.json nachgetragen",
        "✅  entry_unknown-Einträge werden mit echtem P&L aus Flex korrigiert",
        "⚙️  Aktivierung: flex_enabled + flex_token in config.json (Query-ID 1546424 vorbelegt)",
    ],
    "4.1.2": [
        "⚡  stock_md_type Default auf 4 (Delayed-Frozen) — kein Typ-1-Probelauf mehr, kein 300er-Schwall beim Start",
        "✅  Sofort 48/48 Kurse + IB-IV (Tick 106) ohne 10s Wartezeit",
    ],
    "4.1.1": [
        "⚡  IB-IV: Implied Volatility jetzt direkt via Tick 106 aus IB-Streams — kein separater API-Call mehr",
        "⚡  Pacing-Limiter: verhindert 'Max rate of messages exceeded' bei vielen Symbolen",
        "✨  iv_source Config: 'ib' | 'auto' | 'yfinance' — ersetzt alten _iv_yf_only Latch",
    ],
    "4.1.0": [
        "🐛  ComboLeg-Fix: Bot platziert jetzt korrekte Bull Put Spreads (SELL Short / BUY Long) statt Bear Put",
        "🐛  P&L-Fix: Trades ohne bekannten Einstiegspreis zeigen 'unbekannt' statt falsch $0",
        "🐛  Broker-Reconcile: fehlende Fills werden beim nächsten Start automatisch nachgetragen",
        "✨  Trend-Filter: Bull Put wird geblockt wenn Preis unter SMA50 und nahe 52W-Tief",
        "✨  Delta-Fallback (Black-Scholes) wenn IB keine modelGreeks liefert",
    ],
    "4.0.3": [
        "✨  Bracket-Re-Adoption: bestehende TP/SL-Orders werden beim Start wiederhergestellt",
    ],
    "3.2.33": [
        "✨  Entry-Retry: abgelehnte Entry-Orders werden bis zu 3× automatisch neu versucht (60/120/180s Delay)",
        "✨  Status 'Entry Retry X/3' in Offene Positionen — Exit-Button bleibt erreichbar",
    ],
    "3.2.32": [
        "✨  Status-Spalte: Gecancelt / Offen / Schließt… / Fehler / Verfall OTM klar unterschieden",
        "✨  TP Hit mit ✓-Haken, Retry in Amber statt Rot, unbekannte Status zeigen Rohwert statt 'Schließt…'",
    ],
    "3.2.31": [
        "🐛  Paper-Konto: Error 201 Combo-Limit — BAG-Order-Schwelle auf 2 gesenkt (IBKR Paper erlaubt max. 2 aktive Riskless/Guaranteed-Loss Combo-Orders gleichzeitig)",
    ],
    "3.2.30": [
        "🐛  Einstellungen-Felder nicht mehr anklickbar behoben — BooleanVar explizit gesetzt statt Konstruktor-Argument (Windows-CTk Bug)",
    ],
    "3.2.29": [
        "🐛  Hard-Gate nutzt jetzt ausschließlich Min. Credit ($) — Prozent-Floor blockiert Dollar-Einstellung nicht mehr",
    ],
    "3.2.28": [
        "✨  Einstellungen: Min. Credit (% Spread-Breite) jetzt konfigurierbar — verhindert dass 18%-Floor den Dollar-Wert übersteuert",
    ],
    "3.2.27": [
        "🐛  fix: import time fehlte in place_order — NameError beim Platzieren behoben",
        "✨  Akt. P&L wird jetzt direkt aus IB-Portfolio gezogen — auch nach Bot-Neustart ohne bekannten Einstiegspreis",
    ],
    "3.2.22": [
        "🐛  Fenster öffnet wieder — withdraw/deiconify entfernt, after(0) für Maximierung",
    ],
    "3.2.21": [
        "🐛  Shadow-Analyse: platzierte Trades wurden nicht erkannt ('taken' statt 'placed')",
    ],
    "3.2.20": [
        "🐛  Fenster: kein Flackern beim Start mehr — UI wird versteckt gebaut, dann direkt maximiert angezeigt",
    ],
    "3.2.19": [
        "🐛  Analyse: kein zweites Bot-Fenster mehr — läuft jetzt in-process",
        "🐛  Log: Mausrad-Scroll im Dashboard funktioniert jetzt",
        "✨  PDF: fpdf2 wird automatisch installiert wenn fehlend",
        "✨  Backtest: Gesamt-Ergebnis prominent am Ende der Log-Ausgabe",
    ],
    "3.2.18": [
        "✨  Backtest: Min. Score (Entry-Schwelle) jetzt als Parameter in beiden Szenarien",
    ],
    "3.2.17": [
        "✨  Einstellungen: Min. Score in Strategie-Sektion verschoben (kein eigener Abschnitt mehr)",
    ],
    "3.2.16": [
        "✨  Fenster öffnet auf Windows maximiert",
        "✨  Exit-Dialog im Dark-Mode-Style (kein Windows-Systemdialog mehr)",
    ],
    "3.2.15": [
        "🐛  Update-Fix: Nebendateien-Fehler blockieren Update nicht mehr — nur Kern-Fehler (bot.py/launcher.py) stoppen den Download",
        "✨  Fenster-Höhe: max 85% der Bildschirmhöhe (kein Überlappen mehr)",
    ],
    "3.2.14": [
        "✨  Fenster öffnet breiter (1100px) — Exit-Button in Positionen-Tab immer sichtbar",
    ],
    "3.2.13": [
        "🐛  Absturz-Fix: _iv_yf_only global-Deklaration vor erster Verwendung in run_bot",
    ],
    "3.2.12": [
        "⚡  IV-Scan Startup: IB wird sofort übersprungen wenn Preise komplett via yfinance kamen — erster Scan deutlich schneller",
        "✨  Auto-Scroll: standardmäßig aktiv, pausiert nur bei manuellem Scroll nach oben, reaktiviert automatisch beim Runterscrollen ans Ende",
    ],
    "3.2.11": [
        "🐛  Log-Scroll: yview wird jetzt VOR dem Insert geprüft — Auto-Scroll funktioniert wieder korrekt wenn man ganz unten ist",
        "✨  Fenster öffnet zentriert und passt Höhe automatisch an Bildschirmgröße an",
        "🐛  Exit-Button sichtbar: Spaltenbreiten reduziert damit der ✕-Button nicht abgeschnitten wird",
    ],
    "3.2.10": [
        "✨  Log-Scroll: automatisches Scrollen stoppt wenn der User nach oben gescrollt hat — Position bleibt erhalten",
        "✨  Einstellungen: neue Score-Schwelle (Min. Score) konfigurierbar — steuert welche Signale als Trade gewertet werden",
    ],
    "3.2.9": [
        "🐛  Absturz-Fix: UnboundLocalError _iv_yf_only in run_bot — fehlende global-Deklaration behoben",
    ],
    "3.2.8": [
        "⚡  IV-Performance: Bot erkennt nach dem ersten Scan ob IB dauerhaft kein IV liefert — überspringt dann den 10s IB-Warte-Block und holt IV direkt via yfinance (Demo-Account deutlich schneller)",
        "🐛  IV-Logging: Erfolg/Fehler der yfinance Options-Chain wird jetzt im Log sichtbar ([IV SYM] yf-Chain: IV=XX.X%)",
    ],
    "3.2.7": [
        "🐛  IV-Fallback 3: yfinance Options-Chain als letzter Ausweg wenn IB (Type 1+3) keine Options-Daten liefert",
    ],
    "3.2.6": [
        "🐛  IV-Fetch: Aktienkurs aus yfinance wird direkt übergeben — kein doppelter (leerer) IB-Cache-Lookup mehr",
    ],
    "3.2.5": [
        "🆕  IV-Auto-Erkennung: Bot erkennt automatisch ob OPRA Type 1 verfügbar ist — wechselt dauerhaft auf Type 3 (Delayed) wenn nicht (kein manueller Config-Eintrag nötig)",
    ],
    "3.2.3": [
        "🐛  Bear-Put-Guard: Trade wird abgebrochen wenn Short-Strike ≤ Long-Strike — verhindert versehentliche Bear Put Spreads",
        "🐛  Entry-Reload-Schwelle: Positionen mit entry_per_share < $0.10 werden neu aus IB geladen (verhindert $0.01-Phantompreise)",
    ],
    "3.2.2": [
        "🆕  Portfolio: Spalte 'Typ' zeigt Bull Put / Bear Put — abgeleitet aus Short/Long-Strike (Positionen- und Trades-Tab)",
    ],
    "3.2.1": [
        "🐛  Keine Preisdaten: yfinance-Fallback für Symbole die IB-Streaming nicht liefert (Demo-Account / Daten-Farm down)",
    ],
    "3.2.0": [
        "🐛  Keine Preisdaten nach Reconnect behoben: Hintergrund-Streams werden nach IB-Reconnect automatisch neu gestartet",
        "🐛  Sicherheitsnetz: leerer Ticker-Cache beim Scan startet Streams automatisch neu",
    ],
    "3.1.9": [
        "🐛  Error 322 behoben: Kapital-Abfrage nutzt jetzt IB-Cache (accountValues) statt reqAccountSummaryAsync — keine neue Subscription pro Zyklus mehr",
    ],
    "3.1.8": [
        "🐛  Market-Closed-Check jetzt VOR Cancel-Phase — Bracket-Orders bleiben intakt wenn Markt zu ist",
        "🐛  Position landet in exit_retry bis Marktöffnung statt nackt (ohne TP/SL) zu warten",
    ],
    "3.1.7": [
        "🐛  avgCost=0 (Demo-Konto): Einstiegspreis wird jetzt via reqExecutions aus echten Fill-Daten rekonstruiert statt falschem Limit-Order-Preis",
    ],
    "3.1.6": [
        "🐛  Closing-Race: 'closing'-Status nicht mehr in IB-Sync-Ghost-Cleanup — Exit-Order wird nicht sofort gelöscht",
        "🐛  Exit-Limit-Fallback: spread_width × 0.80 wenn Einstiegspreis < $0.10 — verhindert $0.01-Orders bei Demo-Konto",
    ],
    "3.1.5": [
        "🆕  Manueller Exit jetzt auch für Status 'error' und 'exit_retry' möglich",
    ],
    "3.1.4": [
        "🐛  min_credit-Einstellung wurde ignoriert (Key-Mismatch min_credit vs min_credit_abs)",
    ],
    "3.1.3": [
        "🐛  Error 201 re-fix: Exit-Limit ×2 (statt ×5) — ×5 löste Price-based Guaranteed-to-Lose aus",
    ],
    "3.1.2": [
        "🐛  Einstellungen nicht editierbar: Safe-Mode war standardmäßig aktiv (gesperrt) — Default jetzt entsperrt",
    ],
    "3.1.1": [
        "🐛  Einstellungen-Speichern schlug fehl wenn max_daily_loss fehlt (leeres Feld → ValueError)",
    ],
    "1.0.44": [
        "🐛  Akt. P&L Crash behoben (UnboundLocalError 'current' wenn IB-Portfolio-Daten vorhanden)",
        "🐛  CI-Workflow: Release-Build toleriert bereits existierende Releases",
    ],
    "1.0.43": [
        "🆕  Portfolio Chart-Tab: Zeitraum-Filter + Stats jetzt auch im Chart-Tab sichtbar",
        "🐛  Akt. P&L jetzt direkt aus IB Portfolio-Daten (identisch mit CapTrader) statt eigener Berechnung",
    ],
    "1.0.42": [
        "🐛  OTM-verfallene Positionen landen jetzt korrekt in der Trades-Tabelle (als 'OTM verfallen')",
        "🐛  Expired-Positionen werden komplett aus dem State entfernt statt nur als 'done' markiert",
    ],
    "1.0.41": [
        "🆕  Portfolio: Zeitraum-Filter + Stats jetzt im Trades-Tab (wo man die Tabelle sieht)",
        "🆕  Portfolio: Metric-Cards (Broker / Margin / Positionen / P&L) oben in jedem Tab sichtbar",
        "🐛  Abgelaufene Positionen (DTE < 0) werden jetzt automatisch aus dem State entfernt",
    ],
    "1.0.40": [
        "🆕  Portfolio: drei Tabs oben (Positionen / Chart / Trades) statt geteilter Ansicht",
        "🐛  0-DTE-Exit: Bot schließt Positionen jetzt automatisch am Verfallstag (Assignment-Risiko vermeiden)",
        "🐛  UnboundLocalError '_margin_stop' behoben — Bot stürzte bei vollem Portfolio oder Empfehlungs-Modus ab",
    ],
    "1.0.39": [
        "🐛  Error 201 endgültig behoben: Wenn SL-Order weg ist, wird KEINE neue Closing-Bag-Order platziert",
        "🐛  Closing-Bag (BUY short/SELL long) würde mit TP-Leg (BUY long_put) auf selben Contract kollidieren",
        "✅  Fallback: TP+SL werden gecancelt, Position läuft sicher bis Verfall oder 21-DTE-Exit",
        "✅  Primärer Pfad (Modify) bleibt unverändert — kein Konflikt weil gleiche Order-ID",
    ],
    "1.0.38": [
        "🐛  Error 201 Fix (Root Cause): Breakeven-SL modifiziert jetzt die bestehende SL-Order direkt (Modify) statt Cancel + neue Order",
        "🐛  Kein Cancel des TP mehr nötig — TP-Leg (BUY long_put) und BE-SL-Leg (SELL long_put) kollidieren nicht mehr",
        "🐛  Fallback: wenn SL bereits weg (OCA durch TP-Fill), wird nur TP gecancelt und nach Bestätigung neue Order gesetzt",
    ],
    "1.0.37": [
        "🐛  Error 201 Fix: Breakeven-SL wartet jetzt 3s + IB-Sync bevor neue Order — Cancel wird bei IB bestätigt bevor Folge-Order platziert wird",
        "🐛  TP/SL-Stornierungen sperren Symbol nicht mehr fälschlicherweise ('cancelled') — nur unerwartete Cancels sperren",
        "🐛  Race-Condition-Guard: Breakeven-SL wird übersprungen wenn Position bereits geschlossen wird (21-DTE-Exit)",
    ],
    "1.0.36": [
        "🏗️  Neue Architektur: IB Strike-Map beim Start (reqSecDefOptParams) — nur IB-valide Strikes werden gehandelt",
        "🏗️  IB Combo/Bag Pricing im Scan — Bot fragt IB nach dem echten Netto-Credit des gesamten Spreads",
        "✅  Kein 'Qualifizierung fehlgeschlagen' mehr — Strikes werden vor dem Scan gegen IB validiert",
        "✅  Scan-Preis = Trade-Preis — keine Trade-Abbrüche mehr durch Preis-Abweichung zwischen Scan und Trade",
    ],
    "1.0.35": [
        "🐛  IB-Scan: Wartezeit auf IB-Optionspreise von 3s auf 5s erhöht — Long-Ask kam bei weiter OTM Strikes zu spät an",
    ],
    "1.0.34": [
        "🐛  IB-Scan-Fix: Credit wird nur aus IB berechnet wenn BEIDE Legs (Short Bid + Long Ask) Preise haben — verhindert künstlich aufgeblähten Credit wenn Long-Ask fehlt",
    ],
    "1.0.33": [
        "✅  Update-URL zeigt jetzt direkt auf Haupt-Repo (öffentlich) — kein separates Releases-Repo mehr nötig",
    ],
    "1.0.32": [
        "🐛  Update-URL korrigiert (privates Repo → öffentliches Releases-Repo)",
        "✅  Auto-Update funktioniert wieder zuverlässig",
    ],
    "1.0.31": [
        "✅  Scan nutzt jetzt IB Gateway zuerst für Kurs, IV und Options-Preise — yfinance nur noch als Fallback",
        "✅  Signals die den Scan passieren haben jetzt realistische IB-Preise → weniger Trade-Abbrüche durch Preis-Abweichung",
    ],
    "1.0.30": [
        "🐛  already_traded-Fix: 'cancelled'/'failed' blockieren keinen Retry mehr — Signal wird erneut gehandelt wenn kein Fill stattfand",
    ],
    "1.0.29": [
        "🐛  P&L-Fix: IB-Daten werden nur genutzt wenn Short-Leg einen echten Bid hat — sonst yfinance",
        "🐛  Verhindert Stale-Ask ($2.13 für wertlose OTM-Option) der P&L als -$121 statt +$91 anzeigte",
    ],
    "1.0.28": [
        "🐛  P&L-Anzeige korrigiert — kein modelGreeks-Theoriewert mehr für wertlose OTM-Optionen",
        "🐛  Spread-Wert ist jetzt auf Spread-Breite gedeckelt (verhindert P&L-Fehler nahe Verfall)",
    ],
    "1.0.27": [
        "🐛  Bot friert nicht mehr ein — alle yfinance-Aufrufe haben jetzt Timeouts (25s/30s)",
        "🐛  Gesamt-Scan-Timeout nach 120s — Bot setzt Zyklen auch bei langsamer Yahoo-API fort",
    ],
    "1.0.26": [
        "✅  Windows: tzdata eingebaut — ZoneInfo('America/New_York') funktioniert ohne externe Abhängigkeit",
        "✅  Fallback auf UTC-4 (EDT) falls tzdata trotzdem fehlt — Bot scannt jetzt zuverlässig zur Marktöffnung",
    ],
    "1.0.25": [
        "✅  Windows: ICO in sicheren Temp-Pfad kopiert (kein Leerzeichen-Problem in Tcl/Tk)",
    ],
    "1.0.24": [
        "✅  Windows: Icon via Windows-API gesetzt (ctypes) — zuverlässig in Titelleiste und Taskleiste",
    ],
    "1.0.23": [
        "✅  Windows: Fenster- und Taskleisten-Icon jetzt korrekt (ICO statt PNG)",
    ],
    "1.0.22": [
        "✅  Windows: Sidebar-Icon und Fenster-Icon werden jetzt korrekt geladen",
    ],
    "1.0.21": [
        "✅  Windows: saubere Meldung nach Update statt Fehlermeldung beim Neustart",
    ],
    "1.0.20": [
        "🆕  Portfolio-Tab: alle drei Bereiche per Mauziehen vergrößerbar/verkleinerbar",
        "🆕  Chart-Bereich standardmäßig größer als die Tabelle darunter",
        "✅  Chart passt sich automatisch an wenn Bereich gezogen wird",
    ],
    "1.0.19": [
        "✅  Credit und TP-Ziel in offenen Positionen jetzt als Gesamtbetrag ($92 statt $0.92)",
        "✅  Sidebar-Logo: Icon aus icon.png, 'SPREAD BOT' nicht mehr abgeschnitten",
    ],
    "1.0.18": [
        "🆕  Offene Positionen: neue Spalte 'Akt. P&L' zeigt unrealisierten Gewinn/Verlust",
        "✅  Zeitraum-Button 'Alle' umbenannt in 'Gesamt'",
        "✅  Breakeven-SL: Error 201 behoben (TP-Order wird jetzt zuerst storniert)",
        "✅  Marktöffnungszeit-Anzeige korrigiert (09:30 statt 09:29)",
    ],
    "1.0.17": [
        "🆕  P&L GESAMT Karte: Realisiert + Unrealisiert kombiniert mit Aufschlüsselung",
        "🆕  Bot rekonstruiert Spread-Details (Strikes, Credit) aus IB-Positionen beim Start",
        "🆕  Unrealisiertes P&L wird von Bot berechnet und alle 15s im Dashboard angezeigt",
        "✅  Positionen werden auch bei geschlossenem Markt in positions.json geschrieben",
        "✅  MARGIN GEBUNDEN Karte zeigt korrekte Werte auch für ältere Bot-Positionen",
    ],
    "1.0.16": [
        "🆕  Update-Dialog — bei neuem Update wird gefragt ob jetzt aktualisiert werden soll",
        "🆕  Option 'Immer automatisch updaten' im Update-Dialog (kein Dialog mehr)",
        "🆕  Einstellungen: Sicherer Modus — Haken sperrt alle Felder gegen Änderungen",
        "🆕  Einstellungen: 'Standardwerte zurücksetzen' Button",
    ],
    "1.0.15": [
        "🆕  Sidebar-Navigation (Dashboard / Portfolio / Einstellungen / IB-Setup)",
        "🆕  4 Metric-Cards: Broker-Status, Kapital, Positionen, Gesamt P&L",
        "🆕  Live Broker-Status in Sidebar (Verbunden / Getrennt / Verbinde...)",
        "🆕  Verfügbare Mittel werden direkt aus Bot-Log extrahiert und angezeigt",
        "✅  Bot-Status-Karte in Sidebar aktualisiert sich bei Start/Stop",
    ],
    "1.0.14": [
        "🆕  Live-Ticker: Offene Positionen mit DTE, Credit, TP-Ziel, Status",
        "🆕  Zeitraum-Filter: 1W / 1M / 3M / 6M / Alle",
        "🆕  Kumulativer P&L-Chart (Linie über Zeit)",
        "🆕  Stats: Gesamt P&L, Win-Rate, Ø P&L pro Trade, Gesamt seit Start",
        "🆕  Auto-Refresh alle 15 Sekunden während Bot läuft",
        "✅  bot.py schreibt jetzt nach Application Support (gleicher Pfad wie Launcher)",
        "✅  opened_at Timestamp bei neuen Trades",
    ],
    "1.0.13": [
        "🆕  Changelog-Fenster nach Updates (dieses Fenster)",
        "✅  Aktuell-Meldung bleibt 4 Sekunden sichtbar",
        "✅  SSL-Zertifikatsfehler behoben (certifi)",
        "✅  Updates in Application Support (keine Schreibrechtsprobleme mehr)",
        "✅  Config.json bleibt bei Updates erhalten",
        "✅  Fortschrittsbalken beim Download",
        "✅  TWS / IB Gateway Check vor Bot-Start",
    ],
}

# Prefs (getrennt von Config — bleiben bei Reset erhalten)
PREFS_PATH = os.path.join(_BASE, "prefs.json")

def _load_prefs() -> dict:
    try:
        with open(PREFS_PATH) as f:
            return json.load(f)
    except Exception:
        return {}

def _save_prefs(prefs: dict):
    try:
        with open(PREFS_PATH, "w") as f:
            json.dump(prefs, f, indent=2)
    except Exception:
        pass
# ────────────────────────────────────────────────────────────────────────────

DEFAULT_CONFIG = {
    "ib_host":             "127.0.0.1",
    "ib_port":             7496,
    "ib_account":          "",
    "min_vola":            0.28,
    "abstand_y":           0.10,
    "min_credit":          70,
    "min_credit_pct":      0.18,
    "min_risk_reward":     0.20,
    "max_delta":           0.28,
    "max_positions":       8,
    "max_per_sector":      2,
    "scan_intervall":      60,
    "auto_trade":          True,
    "take_profit_pct":     0.70,
    "stop_loss_mult":      2.0,
    "dte_exit":            0,
    "min_available_funds": 2000,
    "max_daily_loss":      500,
    "entry_threshold":     0.60,
    "gateway_restart_time":       "11:45",
    "gateway_restart_window_min": 5,
}

def load_config() -> dict:
    # Vorhandene Config in AppSupport laden
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                return {**DEFAULT_CONFIG, **json.load(f)}
        except Exception:
            pass
    # Beim ersten Start: Bundle-Config migrieren falls vorhanden
    if _BASE != _BUNDLE_BASE:
        bundle_cfg = os.path.join(_BUNDLE_BASE, "config.json")
        if os.path.exists(bundle_cfg):
            try:
                with open(bundle_cfg) as f:
                    data = json.load(f)
                if data.get("ib_account", "").strip():
                    return {**DEFAULT_CONFIG, **data}
            except Exception:
                pass
    return dict(DEFAULT_CONFIG)

def save_config(cfg: dict):
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# ── Design-System ─────────────────────────────────────────────────────────────
C = {
    "bg":        "#080d1a",   # tiefstes Hintergrund
    "surface":   "#0d1526",   # Panel/Card
    "surface2":  "#111e33",   # erhöhte Fläche
    "border":    "#1a2f50",   # subtile Rahmen
    "accent":    "#00c896",   # Cyan-Grün Akzent
    "accent2":   "#0ea5e9",   # Blau für Info
    "green":     "#22c55e",   # Aktiv / Profit
    "green2":    "#4ade80",   # Puls-Hell
    "red":       "#ef4444",   # Gestoppt / Verlust
    "amber":     "#f59e0b",   # Warnung
    "text":      "#e2e8f0",   # Primärtext
    "muted":     "#4a6080",   # Sekundärtext
    "header":    "#060b17",   # Header-Hintergrund
    "dim":       "#2d4a6b",   # Sehr gedämpft (leere Listen, Platzhalter)
}

IB_SETUP_TEXT = """
╔══════════════════════════════════════════════════════════════════════════╗
║         Interactive Brokers Setup — Schritt für Schritt                 ║
╚══════════════════════════════════════════════════════════════════════════╝

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SCHRITT 1 — TWS herunterladen & installieren
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  1. Öffne: www.interactivebrokers.com
  2. Navigiere zu: Handelsplattformen → Trader Workstation (TWS)
  3. Lade TWS herunter (empfohlen: "Latest" Version)
  4. Installiere TWS wie eine normale Anwendung

  ℹ  Alternativ: IB Gateway (leichter, läuft dauerhaft im Hintergrund)


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SCHRITT 2 — Live-Konto bei Interactive Brokers
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  Live Trading:   Echtes Brokerkonto mit echtem Kapital
                  → Konto-Nummer beginnt mit "U"  (z.B. U1234567)

  Konto eröffnen:
  1. Einloggen auf interactivebrokers.com
  2. Konto → Konto eröffnen → Live-Konto


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SCHRITT 3 — TWS starten & einloggen
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  1. Starte TWS
  2. Wähle beim Login "Live Trading"
  3. Gib deine IB-Zugangsdaten ein


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SCHRITT 4 — API aktivieren   ← WICHTIGSTER SCHRITT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  In TWS:   Edit → Global Configuration → API → Settings

  Folgende Einstellungen setzen:

  ✅  "Enable ActiveX and Socket Clients"       AKTIVIEREN
  ✅  "Allow connections from localhost only"    AKTIVIEREN
  ❌  "Read-Only API"                            DEAKTIVIEREN
       (sonst kann der Bot KEINE Orders platzieren!)

  Socket Port:
  ┌───────────────────────────────────────────────────────────┐
  │  TWS Live Trading           →  Port 7496  (Standard)      │
  │  IB Gateway Live            →  Port 4001                  │
  └───────────────────────────────────────────────────────────┘

  → Klicke "OK" dann "Apply"
  → TWS muss NICHT neugestartet werden


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SCHRITT 5 — Account-Nummer herausfinden
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  In TWS:
  • Oben rechts neben deinem Namen steht deine Account-Nummer
  • ODER:  Konto → Kontoauszug → Account-Nummer oben links

  Diese Nummer trägst du in den Einstellungen unter
  "Account-Nummer" ein  (z.B. U1234567)


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SCHRITT 6 — Options-Handel freischalten
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  Der Bot handelt Bull Put Spreads (Options-Strategie).
  Options müssen in deinem IB-Konto freigeschaltet sein.

  In TWS:  Konto → Konto-Management → Handelsberechtigungen
           → Options → Stufe 2 (oder höher) beantragen

  ℹ  Bei manchen Konten muss Options-Handel separat beantragt werden (Stufe 2+)


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SCHRITT 7 — Bot starten
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  Checkliste vor dem ersten Start:

  ☐  TWS läuft und du bist eingeloggt
  ☐  API ist aktiviert  (Schritt 4)
  ☐  Account-Nummer in Einstellungen eingetragen
  ☐  Richtiger Port in Einstellungen  (7496 für TWS Live)
  ☐  "Auto-Trade" in Einstellungen nach Wunsch gesetzt
     (Aus = nur Signale anzeigen,  An = automatisch Orders platzieren)

  → Tab "Dashboard" → "Bot starten" klicken


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 HÄUFIGE FEHLER & LÖSUNGEN
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  ❌  "Connection refused" / "Timeout auf Port 7496"
      → TWS ist nicht geöffnet oder nicht eingeloggt
      → API nicht aktiviert  (Schritt 4 nochmal prüfen)
      → Falscher Port  (TWS Live=7496, Gateway Live=4001)

  ❌  "Error 201: Order rejected"
      → "Read-Only API" ist noch aktiviert → deaktivieren!
      → Options nicht freigeschaltet  (Schritt 6)

  ❌  Bot läuft aber platziert keine Orders
      → Markt ist geschlossen  (NYSE: Mo–Fr 15:30–22:00 MEZ)
      → AUTO_TRADE ist auf "Aus" gestellt
      → IV zu niedrig — kein Signal über den Filter
      → Portfolio voll  (Max. Positionen erreicht)

  ❌  Bot startet nicht (Python-Fehler)
      → Abhängigkeiten nicht installiert
      → install_mac.sh bzw. install_windows.bat nochmal ausführen
""".strip()


class ChangelogDialog(ctk.CTkToplevel):
    """Zeigt nach einem Auto-Update die Änderungen der neuen Version an."""

    def __init__(self, parent: ctk.CTk, version: str, changes: list, on_done):
        super().__init__(parent)
        self.title(f"Update installiert — v{version}")
        self.geometry("500x380")
        self.resizable(False, False)
        self.grab_set()
        self.lift()
        self.focus_force()
        self._on_done   = on_done
        self._no_more   = ctk.BooleanVar(value=False)
        self._build(version, changes)

    def _build(self, version: str, changes: list):
        # Header
        hdr = ctk.CTkFrame(self, height=54, corner_radius=0, fg_color=C["header"])
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="  ⬡  BULL PUT SPREAD BOT",
                     font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=C["accent"]).pack(side="left", padx=12, pady=14)
        ctk.CTkLabel(hdr, text=f"v{version}  ",
                     font=ctk.CTkFont(size=12),
                     text_color=C["muted"]).pack(side="right", pady=14)

        # Titel
        ctk.CTkLabel(self, text="Was ist neu?",
                     font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=C["text"],
                     fg_color=C["surface2"]).pack(fill="x", padx=0, pady=0, ipady=8)

        # Änderungsliste
        scroll = ctk.CTkScrollableFrame(self, fg_color=C["surface"],
                                        corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=0, pady=0)
        for line in changes:
            ctk.CTkLabel(scroll, text=f"  {line}",
                         font=ctk.CTkFont(size=12),
                         text_color=C["text"],
                         anchor="w").pack(fill="x", padx=8, pady=4)

        # Footer
        foot = ctk.CTkFrame(self, height=56, corner_radius=0,
                            fg_color=C["surface2"])
        foot.pack(fill="x")
        foot.pack_propagate(False)

        ctk.CTkCheckBox(foot, text="In Zukunft nicht mehr anzeigen",
                        variable=self._no_more,
                        font=ctk.CTkFont(size=11),
                        text_color=C["muted"],
                        fg_color=C["accent"], hover_color="#009e78",
                        checkmark_color="#000000").pack(side="left", padx=16, pady=16)

        ctk.CTkButton(foot, text="OK  ✓", width=110, height=34,
                      fg_color=C["accent"], hover_color="#009e78",
                      text_color="#000000",
                      font=ctk.CTkFont(size=13, weight="bold"),
                      command=self._close).pack(side="right", padx=16, pady=10)

    def _close(self):
        self._on_done(self._no_more.get())
        self.destroy()


class UpdateDialog(ctk.CTkToplevel):
    """Fragt den Benutzer ob ein gefundenes Update installiert werden soll."""

    def __init__(self, parent: ctk.CTk, current_v: str, remote_v: str, on_result):
        """on_result(do_update: bool, always_auto: bool)"""
        super().__init__(parent)
        self.title("Update verfügbar")
        self.geometry("440x270")
        self.resizable(False, False)
        self.grab_set()
        self.lift()
        self.focus_force()
        self._on_result   = on_result
        self._always_auto = ctk.BooleanVar(value=False)
        self._build(current_v, remote_v)

    def _build(self, current_v: str, remote_v: str):
        hdr = ctk.CTkFrame(self, height=54, corner_radius=0, fg_color=C["header"])
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="  ⬡  UPDATE VERFÜGBAR",
                     font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=C["accent"]).pack(side="left", padx=12, pady=14)

        body = ctk.CTkFrame(self, fg_color=C["surface"], corner_radius=0)
        body.pack(fill="both", expand=True)

        ctk.CTkLabel(body,
                     text=f"v{current_v}   →   v{remote_v}",
                     font=ctk.CTkFont(size=20, weight="bold"),
                     text_color=C["accent"]).pack(pady=(22, 6))

        ctk.CTkLabel(body,
                     text="Eine neue Version ist verfügbar.\nMöchtest du jetzt updaten?",
                     font=ctk.CTkFont(size=12),
                     text_color=C["text"],
                     justify="center").pack(pady=(0, 16))

        ctk.CTkCheckBox(body,
                        text="Immer automatisch updaten (kein Dialog mehr)",
                        variable=self._always_auto,
                        font=ctk.CTkFont(size=11),
                        text_color=C["muted"],
                        fg_color=C["accent"], hover_color="#009e78",
                        checkmark_color="#000000").pack(pady=(0, 4))

        foot = ctk.CTkFrame(self, height=56, corner_radius=0, fg_color=C["surface2"])
        foot.pack(fill="x")
        foot.pack_propagate(False)

        ctk.CTkButton(foot, text="Später", width=100, height=34,
                      fg_color=C["surface"], hover_color=C["border"],
                      text_color=C["muted"],
                      font=ctk.CTkFont(size=12),
                      command=self._skip).pack(side="left", padx=16, pady=11)

        ctk.CTkButton(foot, text="Jetzt updaten  ↓", width=160, height=34,
                      fg_color=C["accent"], hover_color="#009e78",
                      text_color="#000000",
                      font=ctk.CTkFont(size=13, weight="bold"),
                      command=self._do_update).pack(side="right", padx=16, pady=11)

    def _do_update(self):
        self._on_result(True, self._always_auto.get())
        self.destroy()

    def _skip(self):
        self._on_result(False, self._always_auto.get())
        self.destroy()


class SetupWizard(ctk.CTkToplevel):
    """Erststart-Wizard: führt den Kunden durch Platform / Software / Modus / Account."""

    # Port-Matrix: (software, modus) → port
    _PORTS = {
        ("TWS",     "Live"):  7496,
        ("TWS",     "Paper"): 7497,
        ("Gateway", "Live"):  4001,
        ("Gateway", "Paper"): 4002,
    }

    def __init__(self, parent: ctk.CTk, cfg: dict, on_done):
        super().__init__(parent)
        self.title("Ersteinrichtung")
        self.geometry("560x480")
        self.resizable(False, False)
        self.grab_set()           # Modal — Hauptfenster blockiert
        self.lift()
        self.focus_force()

        self._cfg    = cfg
        self._done   = on_done
        self._step   = 0

        # Wizard-State
        self._platform  = ctk.StringVar(value="Desktop")
        self._software  = ctk.StringVar(value="TWS")
        self._modus     = ctk.StringVar(value="Live")
        self._account   = ctk.StringVar(value=cfg.get("ib_account", ""))
        self._host      = ctk.StringVar(value=cfg.get("ib_host", "127.0.0.1"))

        self._build()

    def _build(self):
        # Header
        hdr = ctk.CTkFrame(self, height=54, corner_radius=0,
                           fg_color=("#111827", "#111827"))
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="  Ersteinrichtung",
                     font=ctk.CTkFont(size=16, weight="bold"),
                     text_color="#38bdf8").pack(side="left", padx=8, pady=10)
        self._step_lbl = ctk.CTkLabel(hdr, text="Schritt 1 / 4",
                                      font=ctk.CTkFont(size=11),
                                      text_color="#64748b")
        self._step_lbl.pack(side="right", padx=16)

        # Content area
        self._content = ctk.CTkFrame(self, fg_color="transparent")
        self._content.pack(fill="both", expand=True, padx=28, pady=10)

        # Navigation
        nav = ctk.CTkFrame(self, fg_color="transparent")
        nav.pack(fill="x", padx=28, pady=(0, 20))
        self._back_btn = ctk.CTkButton(nav, text="← Zurück", width=110, height=36,
                                       fg_color=("#374151", "#374151"),
                                       hover_color=("#4b5563", "#4b5563"),
                                       command=self._back)
        self._back_btn.pack(side="left")
        self._next_btn = ctk.CTkButton(nav, text="Weiter →", width=130, height=36,
                                       fg_color="#0369a1", hover_color="#075985",
                                       font=ctk.CTkFont(weight="bold"),
                                       command=self._next)
        self._next_btn.pack(side="right")

        self._show_step()

    def _clear_content(self):
        for w in self._content.winfo_children():
            w.destroy()

    def _show_step(self):
        self._clear_content()
        self._step_lbl.configure(text=f"Schritt {self._step + 1} / 3")
        self._back_btn.configure(state="normal" if self._step > 0 else "disabled")
        self._next_btn.configure(text="Fertig  ✓" if self._step == 2 else "Weiter →")

        steps = [self._step_platform, self._step_software, self._step_account]
        steps[self._step]()

    # ── Step 1: Platform ──────────────────────────────────────────────────────
    def _step_platform(self):
        ctk.CTkLabel(self._content,
                     text="Wo läuft der Bot?",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", pady=(8, 4))
        ctk.CTkLabel(self._content,
                     text="Wähle aus wo IB Gateway / TWS installiert ist.",
                     text_color="#94a3b8", font=ctk.CTkFont(size=12)).pack(anchor="w", pady=(0, 16))

        for val, title, desc in [
            ("Desktop",
             "Gleicher Computer  (Mac / Windows)",
             "Bot und TWS / IB Gateway laufen auf demselben Rechner.\nHost bleibt 127.0.0.1"),
            ("Server",
             "Externer Server  (Linux VPS / Strato)",
             "IB Gateway läuft auf einem anderen Rechner im Netzwerk.\nDu gibst die IP-Adresse des Servers ein."),
        ]:
            f = ctk.CTkFrame(self._content,
                             fg_color=("#1e293b", "#1e293b"),
                             corner_radius=8)
            f.pack(fill="x", pady=4)
            rb = ctk.CTkRadioButton(f, text=title, variable=self._platform, value=val,
                                    font=ctk.CTkFont(size=13, weight="bold"),
                                    command=self._show_step)
            rb.pack(anchor="w", padx=14, pady=(10, 2))
            ctk.CTkLabel(f, text=desc, text_color="#64748b",
                         font=ctk.CTkFont(size=11), justify="left").pack(anchor="w", padx=32, pady=(0, 10))

        if self._platform.get() == "Server":
            ctk.CTkLabel(self._content, text="IP-Adresse des Servers:",
                         font=ctk.CTkFont(size=12)).pack(anchor="w", pady=(12, 2))
            ctk.CTkEntry(self._content, textvariable=self._host,
                         width=200, placeholder_text="z.B. 192.168.1.10").pack(anchor="w")

    # ── Step 2: Software + Modus ──────────────────────────────────────────────
    def _step_software(self):
        ctk.CTkLabel(self._content,
                     text="Welche IB-Software verwendest du?",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", pady=(8, 4))
        ctk.CTkLabel(self._content,
                     text="Beide funktionieren mit dem Bot. IB Gateway empfohlen für Hintergrundbetrieb.",
                     text_color="#94a3b8", font=ctk.CTkFont(size=12)).pack(anchor="w", pady=(0, 8))

        for val, title, desc in [
            ("TWS",
             "Trader Workstation  (TWS)",
             "Die vollständige Handelsplattform mit grafischer Oberfläche.\n"
             "Muss offen und eingeloggt bleiben."),
            ("Gateway",
             "IB Gateway  (empfohlen)",
             "Leichtgewichtige Version ohne große Oberfläche.\n"
             "Ideal für Hintergrundbetrieb — weniger RAM, kein großes Fenster."),
        ]:
            f = ctk.CTkFrame(self._content,
                             fg_color=("#1e293b", "#1e293b"),
                             corner_radius=8)
            f.pack(fill="x", pady=3)
            rb = ctk.CTkRadioButton(f, text=title, variable=self._software, value=val,
                                    font=ctk.CTkFont(size=13, weight="bold"))
            rb.pack(anchor="w", padx=14, pady=(10, 2))
            ctk.CTkLabel(f, text=desc, text_color="#64748b",
                         font=ctk.CTkFont(size=11), justify="left").pack(anchor="w", padx=32, pady=(0, 10))

        ctk.CTkLabel(self._content,
                     text="Konto-Modus:",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", pady=(10, 4))
        for val, title, desc in [
            ("Live",  "Live Trading",   "Echtes Konto — Orders werden als Empfehlungen angezeigt."),
            ("Paper", "Paper Trading",  "Simuliertes Konto — Orders werden automatisch platziert."),
        ]:
            f = ctk.CTkFrame(self._content,
                             fg_color=("#1e293b", "#1e293b"),
                             corner_radius=8)
            f.pack(fill="x", pady=3)
            rb = ctk.CTkRadioButton(f, text=title, variable=self._modus, value=val,
                                    font=ctk.CTkFont(size=13, weight="bold"))
            rb.pack(anchor="w", padx=14, pady=(10, 2))
            ctk.CTkLabel(f, text=desc, text_color="#64748b",
                         font=ctk.CTkFont(size=11), justify="left").pack(anchor="w", padx=32, pady=(0, 10))

    # ── Step 3: Account ───────────────────────────────────────────────────────
    def _step_account(self):
        sw    = self._software.get()
        modus = self._modus.get()
        port  = self._PORTS[(sw, modus)]
        is_paper = modus == "Paper"

        ctk.CTkLabel(self._content,
                     text="Deine IB Account-Nummer",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", pady=(8, 4))

        # Summary box
        summary = (f"  Software:  {sw}   |   Modus: {modus} Trading   |   Port: {port}\n"
                   f"  Host:  {self._host.get()}")
        sf = ctk.CTkFrame(self._content, fg_color=("#0f172a", "#0f172a"), corner_radius=6)
        sf.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(sf, text=summary, font=ctk.CTkFont(family="Courier", size=11),
                     text_color="#38bdf8", justify="left").pack(padx=12, pady=8)

        hint = "DUxxxxxxx  (Paper-Konto beginnt mit DU)" if is_paper else "Uxxxxxxx  (Live-Konto beginnt mit U)"
        ph   = "DU1234567" if is_paper else "U1234567"
        ctk.CTkLabel(self._content,
                     text=f"Account-Nummer  ({hint}):",
                     font=ctk.CTkFont(size=12)).pack(anchor="w", pady=(4, 2))
        e = ctk.CTkEntry(self._content, textvariable=self._account,
                         width=200, font=ctk.CTkFont(size=13),
                         placeholder_text=ph)
        e.pack(anchor="w")
        e.focus()

        ctk.CTkLabel(self._content,
                     text=f"In TWS/{sw} findest du sie oben rechts neben deinem Namen.",
                     text_color="#64748b", font=ctk.CTkFont(size=11)).pack(anchor="w", pady=(6, 0))

        self._err_lbl = ctk.CTkLabel(self._content, text="",
                                     text_color="#f87171", font=ctk.CTkFont(size=12))
        self._err_lbl.pack(anchor="w", pady=(4, 0))

    # ── Navigation ────────────────────────────────────────────────────────────
    def _back(self):
        if self._step > 0:
            self._step -= 1
            self._show_step()

    def _next(self):
        if self._step == 2:
            self._finish()
        else:
            self._step += 1
            self._show_step()

    def _finish(self):
        acct = self._account.get().strip()
        if not acct:
            self._err_lbl.configure(text="⚠  Bitte Account-Nummer eingeben.")
            return

        sw    = self._software.get()
        modus = self._modus.get()
        self._cfg["ib_account"] = acct
        self._cfg["ib_host"]    = self._host.get().strip() or "127.0.0.1"
        self._cfg["ib_port"]    = self._PORTS[(sw, modus)]
        save_config(self._cfg)

        self._done()
        self.destroy()


class BotLauncher(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(f"Bull Put Spread Bot  v{VERSION}")
        self.minsize(1060, 580)

        self.cfg           = load_config()
        self._stop_event      = None
        self._bot_thread      = None
        self._queue           = queue_module.Queue()
        self._running         = False
        self._intentional_stop = False
        self._start_time   = None   # für Uptime-icker
        self._pulse_state  = False

        self.configure(fg_color=C["bg"])
        self._set_icon()
        self._build_ui()
        self._poll_queue()

        # Maximieren nach UI-Build — after(0) stellt sicher dass CTk fertig ist
        if sys.platform == "win32":
            self.after(0, lambda: self.state("zoomed"))
        else:
            self.update_idletasks()
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            w, h = max(1100, min(1280, sw - 80)), min(700, int(sh * 0.85))
            x = (sw - w) // 2
            y = (sh - h) // 2
            self.geometry(f"{w}x{h}+{x}+{y}")

        # Erststart-Wizard wenn noch keine Account-Nummer gesetzt
        if not self.cfg.get("ib_account", "").strip():
            self.after(200, self._show_wizard)
        else:
            # Check for updates silently in background
            threading.Thread(target=self._check_for_updates, daemon=True).start()

        # Changelog nach Update anzeigen (nur einmal pro Version)
        self.after(600, self._maybe_show_changelog)

    def _set_icon(self):
        try:
            if sys.platform == "win32":
                ico_src = None
                for base in [_BASE, _BUNDLE_BASE] + ([sys._MEIPASS] if hasattr(sys, "_MEIPASS") else []):
                    p = os.path.join(base, "icons", "icon.ico")
                    if os.path.exists(p):
                        ico_src = p
                        break
                if ico_src:
                    # Kopiere ICO in sicheren Pfad ohne Leerzeichen (Tcl/Tk mag keine)
                    import tempfile
                    ico_path = os.path.join(tempfile.gettempdir(), "bpsb_icon.ico")
                    try:
                        shutil.copy2(ico_src, ico_path)
                    except Exception:
                        ico_path = ico_src
                    try:
                        self.iconbitmap(ico_path)
                    except Exception:
                        pass
                    self.after(300, lambda p=ico_path: self._set_icon_win32(p))
                return
            from PIL import Image, ImageTk
            path = os.path.join(_BASE, "icons", "icon.png")
            if not os.path.exists(path):
                path = os.path.join(_BUNDLE_BASE, "icons", "icon.png")
            if not os.path.exists(path) and hasattr(sys, "_MEIPASS"):
                path = os.path.join(sys._MEIPASS, "icons", "icon.png")
            img  = Image.open(path).resize((256, 256), Image.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self.wm_iconphoto(True, photo)
            self._icon_ref = photo
            if sys.platform == "darwin":
                try:
                    import AppKit  # type: ignore[import-untyped]
                    ns_img = AppKit.NSImage.alloc().initWithContentsOfFile_(path)
                    AppKit.NSApp.setApplicationIconImage_(ns_img)
                except Exception:
                    pass
        except Exception:
            pass

    def _set_icon_win32(self, ico_path: str):
        try:
            import ctypes
            WM_SETICON = 0x0080
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x00000010
            hIcon = ctypes.windll.user32.LoadImageW(
                None, ico_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | 0x00000040)
            if hIcon:
                hwnd = self.winfo_id()
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 0, hIcon)
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 1, hIcon)
        except Exception:
            pass

    def _show_wizard(self):
        SetupWizard(self, self.cfg, on_done=self._wizard_done)

    def _wizard_done(self):
        """Wird aufgerufen wenn Wizard abgeschlossen — Config neu laden + Update prüfen."""
        self.cfg = load_config()
        # Settings-Felder aktualisieren
        for key, widget in getattr(self, "_fields", {}).items():
            if isinstance(widget, ctk.BooleanVar):
                widget.set(bool(self.cfg.get(key, True)))
            elif not isinstance(widget, ctk.CTkOptionMenu):
                widget.delete(0, "end")
                widget.insert(0, str(self.cfg.get(key, "")))
        threading.Thread(target=self._check_for_updates, daemon=True).start()

    def _maybe_show_changelog(self):
        """Zeigt Changelog einmal nach Update — respektiert 'nicht mehr anzeigen'."""
        prefs = _load_prefs()
        if prefs.get("skip_changelog"):
            return
        last = prefs.get("last_shown_version")
        if last is None:
            # Erstinstallation — Version still setzen, kein Dialog
            prefs["last_shown_version"] = VERSION
            _save_prefs(prefs)
            return
        if last == VERSION:
            return  # Schon für diese Version angezeigt
        changes = CHANGELOG.get(VERSION)
        if not changes:
            # Keine Einträge → Version trotzdem markieren
            prefs["last_shown_version"] = VERSION
            _save_prefs(prefs)
            return
        self._show_changelog(VERSION, changes)

    def _show_changelog(self, version: str, changes: list):
        def on_done(skip_future: bool):
            prefs = _load_prefs()
            prefs["last_shown_version"] = VERSION
            if skip_future:
                prefs["skip_changelog"] = True
            _save_prefs(prefs)
        ChangelogDialog(self, version, changes, on_done)

    # ── UI ───────────────────────────────────────────────────────────────────

    def _build_ui(self):
        # ── Accent-Linie (ganz oben) ──────────────────────────────────────────
        ctk.CTkFrame(self, height=3, corner_radius=0,
                     fg_color=C["accent"]).pack(fill="x")

        # ── Update-Banner (versteckt bis Update gefunden) ─────────────────────
        self._update_bar = ctk.CTkFrame(self, height=0, corner_radius=0,
                                        fg_color=("#0c2340", "#0c2340"))
        self._update_bar.pack(fill="x")
        self._update_bar.pack_propagate(False)

        # ── Haupt-Layout: Sidebar links, Content rechts ───────────────────────
        main = ctk.CTkFrame(self, fg_color=C["bg"], corner_radius=0)
        main.pack(fill="both", expand=True)

        # ── SIDEBAR ───────────────────────────────────────────────────────────
        sb = ctk.CTkFrame(main, width=200, corner_radius=0,
                          fg_color=C["header"])
        sb.pack(side="left", fill="y")
        sb.pack_propagate(False)

        # Logo
        logo = ctk.CTkFrame(sb, fg_color="transparent", height=82)
        logo.pack(fill="x", pady=(0, 4))
        logo.pack_propagate(False)

        # Icon: echtes icon.png laden (Fallback: Text-Symbol)
        _icon_lbl_kwargs: dict = {"text": "⬡",
                                  "font": ctk.CTkFont(size=26),
                                  "text_color": C["accent"]}
        try:
            from PIL import Image
            _icon_path = os.path.join(_BASE, "icons", "icon.png")
            if not os.path.exists(_icon_path):
                _icon_path = os.path.join(_BUNDLE_BASE, "icons", "icon.png")
            # Windows one-file EXE: bundled files liegen in sys._MEIPASS
            if not os.path.exists(_icon_path) and hasattr(sys, "_MEIPASS"):
                _icon_path = os.path.join(sys._MEIPASS, "icons", "icon.png")
            if os.path.exists(_icon_path):
                _img = ctk.CTkImage(
                    light_image=Image.open(_icon_path),
                    dark_image=Image.open(_icon_path),
                    size=(38, 38))
                _icon_lbl_kwargs = {"text": "", "image": _img}
        except Exception:
            pass
        ctk.CTkLabel(logo, **_icon_lbl_kwargs).pack(side="left", padx=(12, 8), pady=20)

        ttl = ctk.CTkFrame(logo, fg_color="transparent")
        ttl.pack(side="left", pady=18)
        ctk.CTkLabel(ttl, text="BULL PUT",
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=C["text"]).pack(anchor="w")
        ctk.CTkLabel(ttl, text="SPREAD BOT",
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=C["accent"]).pack(anchor="w")

        ctk.CTkFrame(sb, height=1, corner_radius=0,
                     fg_color=C["border"]).pack(fill="x", padx=12, pady=(0, 8))

        # Bot-Status-Karte
        self._sb_status_card = ctk.CTkFrame(sb, fg_color=C["surface2"],
                                             corner_radius=10)
        self._sb_status_card.pack(fill="x", padx=12, pady=(0, 10))
        self._sb_bot_lbl = ctk.CTkLabel(
            self._sb_status_card,
            text="⏹  BOT GESTOPPT",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=C["red"])
        self._sb_bot_lbl.pack(pady=(8, 2))
        self._uptime_lbl = ctk.CTkLabel(
            self._sb_status_card, text="",
            font=ctk.CTkFont(family="Courier", size=10),
            text_color=C["muted"])
        self._uptime_lbl.pack(pady=(0, 8))

        # Broker-Status-Karte
        self._sb_broker_card = ctk.CTkFrame(sb, fg_color=C["surface2"],
                                             corner_radius=10)
        self._sb_broker_card.pack(fill="x", padx=12, pady=(0, 12))
        self._sb_broker_lbl = ctk.CTkLabel(
            self._sb_broker_card,
            text="⚫  Broker: —",
            font=ctk.CTkFont(size=11),
            text_color=C["muted"])
        self._sb_broker_lbl.pack(pady=(8, 2))
        self._sb_funds_lbl = ctk.CTkLabel(
            self._sb_broker_card, text="",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=C["text"])
        self._sb_funds_lbl.pack(pady=(0, 8))

        ctk.CTkFrame(sb, height=1, corner_radius=0,
                     fg_color=C["border"]).pack(fill="x", padx=12, pady=(0, 8))

        # Navigation
        self._pages: dict[str, ctk.CTkFrame] = {}
        self._nav_btns: dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("  📊   Dashboard",  "dashboard"),
            ("  📁   Portfolio",  "history"),
            ("  ⚙️   Einstellungen", "settings"),
            ("  📖   IB-Setup",   "guide"),
            ("  🧪   Backtest",   "backtest"),
            ("  📈   Analyse",    "analyse"),
        ]
        for label, key in nav_items:
            btn = ctk.CTkButton(
                sb, text=label, height=42, anchor="w",
                font=ctk.CTkFont(size=13),
                fg_color="transparent", hover_color=C["surface2"],
                text_color=C["muted"], corner_radius=8,
                command=lambda k=key: self._show_page(k))
            btn.pack(fill="x", padx=8, pady=2)
            self._nav_btns[key] = btn

        # Version am Seitenleisten-Fuß
        ctk.CTkLabel(sb, text=f"v{VERSION}",
                     font=ctk.CTkFont(size=10),
                     text_color=C["border"]).pack(side="bottom", pady=10)

        # ── CONTENT-BEREICH ───────────────────────────────────────────────────
        content = ctk.CTkFrame(main, fg_color=C["bg"], corner_radius=0)
        content.pack(side="left", fill="both", expand=True)

        for key in ["dashboard", "history", "settings", "guide", "backtest", "analyse"]:
            f = ctk.CTkFrame(content, fg_color=C["surface"], corner_radius=0)
            self._pages[key] = f

        self._build_dashboard(self._pages["dashboard"])
        self._build_history(self._pages["history"])
        self._build_settings(self._pages["settings"])
        self._build_guide(self._pages["guide"])
        self._build_backtest(self._pages["backtest"])
        self._build_analyse(self._pages["analyse"])

        # Status-dot Compat (bleibt für interne Logik)
        self._status_dot = self._sb_bot_lbl

        self._show_page("dashboard")

    def _show_page(self, key: str):
        for k, frame in self._pages.items():
            frame.pack_forget()
        self._pages[key].pack(fill="both", expand=True)
        for k, btn in self._nav_btns.items():
            active = k == key
            btn.configure(
                fg_color=C["surface2"] if active else "transparent",
                text_color=C["accent"] if active else C["muted"],
                font=ctk.CTkFont(size=13, weight="bold" if active else "normal"))

    # ── Dashboard tab ────────────────────────────────────────────────────────

    def _build_dashboard(self, parent):
        parent.configure(fg_color=C["surface"])

        # ── Metric Cards ──────────────────────────────────────────────────────
        cards_row = ctk.CTkFrame(parent, fg_color="transparent")
        cards_row.pack(fill="x", padx=10, pady=(10, 6))

        def make_card(parent, title, icon, sub=False):
            card = ctk.CTkFrame(parent, fg_color=C["surface2"], corner_radius=10)
            card.pack(side="left", fill="both", expand=True, padx=4)
            ctk.CTkLabel(card, text=f"{icon}  {title}",
                         font=ctk.CTkFont(size=9, weight="bold"),
                         text_color=C["muted"]).pack(anchor="w", padx=10, pady=(8, 0))
            val_lbl = ctk.CTkLabel(card, text="—",
                                   font=ctk.CTkFont(size=16, weight="bold"),
                                   text_color=C["text"])
            val_lbl.pack(anchor="w", padx=10, pady=(2, 0 if sub else 8))
            if sub:
                sub_lbl = ctk.CTkLabel(card, text="",
                                       font=ctk.CTkFont(size=9),
                                       text_color=C["muted"])
                sub_lbl.pack(anchor="w", padx=10, pady=(0, 8))
                return val_lbl, sub_lbl
            return val_lbl

        self._card_broker  = make_card(cards_row, "BROKER",          "🔌")
        self._card_funds   = make_card(cards_row, "MARGIN GEBUNDEN", "💰")
        self._card_pos     = make_card(cards_row, "POSITIONEN",      "📋")
        self._card_pnl, self._card_pnl_sub = make_card(
            cards_row, "P&L GESAMT", "📈", sub=True)

        # ── Steuerleiste ──────────────────────────────────────────────────────
        ctrl = ctk.CTkFrame(parent, fg_color=C["surface2"], corner_radius=10)
        ctrl.pack(fill="x", padx=10, pady=(0, 6))

        btn_area = ctk.CTkFrame(ctrl, fg_color="transparent")
        btn_area.pack(side="left", padx=12, pady=10)

        self._start_btn = ctk.CTkButton(
            btn_area, text="▶  STARTEN", width=160, height=44,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=C["accent"], hover_color="#009e78",
            text_color="#000000",
            corner_radius=8,
            command=self._start_bot)
        self._start_btn.pack(side="left", padx=(0, 8))

        self._stop_btn = ctk.CTkButton(
            btn_area, text="⏹  STOPPEN", width=140, height=44,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=C["surface"], hover_color=C["border"],
            text_color=C["red"], border_width=1, border_color=C["red"],
            corner_radius=8,
            state="disabled", command=self._stop_bot)
        self._stop_btn.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            btn_area, text="⌫  Log", width=80, height=44,
            font=ctk.CTkFont(size=12),
            fg_color=C["surface"], hover_color=C["border"],
            text_color=C["muted"], corner_radius=8,
            command=self._clear_log).pack(side="left")

        # ── Log-Bereich ───────────────────────────────────────────────────────
        log_header = ctk.CTkFrame(parent, fg_color="transparent")
        log_header.pack(fill="x", padx=12, pady=(4, 2))
        ctk.CTkLabel(log_header, text="▸ LIVE LOG",
                     font=ctk.CTkFont(size=10, weight="bold"),
                     text_color=C["muted"]).pack(side="left")
        self._log_count_lbl = ctk.CTkLabel(log_header, text="",
                     font=ctk.CTkFont(family="Courier", size=10),
                     text_color=C["muted"])
        self._log_count_lbl.pack(side="right")

        # ── Log-Suche ─────────────────────────────────────────────────────────
        log_search_bar = ctk.CTkFrame(parent, fg_color=C["surface2"], corner_radius=8)
        log_search_bar.pack(fill="x", padx=12, pady=(0, 4))

        self._log_search_var = ctk.StringVar()
        self._log_search_entry = ctk.CTkEntry(
            log_search_bar, textvariable=self._log_search_var,
            placeholder_text="Log durchsuchen ...",
            font=ctk.CTkFont(size=12),
            fg_color=C["bg"], border_color=C["border"],
            text_color=C["text"], height=30)
        self._log_search_entry.pack(side="left", fill="x", expand=True, padx=(8, 6), pady=6)

        self._log_search_count_lbl = ctk.CTkLabel(
            log_search_bar, text="",
            font=ctk.CTkFont(family="Courier", size=10),
            text_color=C["muted"])
        self._log_search_count_lbl.pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            log_search_bar, text="✕", width=28, height=28,
            fg_color="transparent", hover_color=C["border"],
            text_color=C["muted"], corner_radius=6,
            command=self._clear_log_search).pack(side="left", padx=(0, 6))

        self._log_search_var.trace_add("write", lambda *_: self._apply_log_filter())
        self._log_search_entry.bind("<Escape>", lambda e: self._clear_log_search())

        self._log = ctk.CTkTextbox(
            parent,
            font=ctk.CTkFont(family="Courier", size=12),
            state="disabled", wrap="word",
            fg_color=C["bg"],
            text_color="#7ca4c0",
            corner_radius=8,
            border_width=1,
            border_color=C["border"])
        self._log.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # Farb-Tags für den Log (via tkinter-Unterlage)
        tb = self._log._textbox
        tb.tag_configure("green",  foreground="#22c55e")
        tb.tag_configure("red",    foreground="#ef4444")
        tb.tag_configure("amber",  foreground="#f59e0b")
        tb.tag_configure("cyan",   foreground="#00c896")
        tb.tag_configure("blue",   foreground="#60a5fa")
        tb.tag_configure("dim",    foreground="#2d4a6b")
        tb.tag_configure("white",  foreground="#e2e8f0")
        tb.tag_configure("hidden", elide=True)  # ausgeblendete Zeilen bei aktiver Log-Suche
        self._log_lines  = 0
        self._log_search_query = ""
        self._log_search_hits  = 0
        self._auto_scroll = True  # An bis User manuell nach oben scrollt

        def _check_at_bottom():
            self._auto_scroll = tb.yview()[1] >= 0.999

        def _on_log_scroll(event=None):
            self._log.after(30, _check_at_bottom)

        def _on_mousewheel(event):
            # Windows: event.delta in Vielfachen von 120; Linux: Button-4/5
            if event.num == 4:
                tb.yview_scroll(-3, "units")
            elif event.num == 5:
                tb.yview_scroll(3, "units")
            else:
                tb.yview_scroll(-1 * (event.delta // 120), "units")
            self._log.after(30, _check_at_bottom)
            return "break"  # verhindert doppeltes Scrollen

        for widget in [tb, self._log]:
            widget.bind("<MouseWheel>", _on_mousewheel, add="+")
            widget.bind("<Button-4>",   _on_mousewheel, add="+")
            widget.bind("<Button-5>",   _on_mousewheel, add="+")
        tb.bind("<KeyPress>", _on_log_scroll)
        try:
            for child in self._log.winfo_children():
                child.bind("<MouseWheel>",      _on_mousewheel, add="+")
                child.bind("<Button-4>",        _on_mousewheel, add="+")
                child.bind("<Button-5>",        _on_mousewheel, add="+")
                child.bind("<ButtonRelease-1>", _on_log_scroll)
        except Exception:
            pass

    # ── History tab ──────────────────────────────────────────────────────────

    def _build_history(self, parent):
        import tkinter as tk
        parent.configure(fg_color=C["surface"])
        self._current_period = "Gesamt"
        self._period_btn_refs: dict[str, ctk.CTkButton] = {}
        self._portfolio_tab_refs: dict[str, ctk.CTkButton] = {}
        self._portfolio_sub_frames: dict[str, ctk.CTkFrame] = {}

        # ── Metric-Cards (gleiche Karten wie Dashboard) ───────────────────────
        def make_pf_card(parent, title, icon, sub=False):
            card = ctk.CTkFrame(parent, fg_color=C["surface2"], corner_radius=10)
            card.pack(side="left", fill="both", expand=True, padx=4)
            ctk.CTkLabel(card, text=f"{icon}  {title}",
                         font=ctk.CTkFont(size=9, weight="bold"),
                         text_color=C["muted"]).pack(anchor="w", padx=10, pady=(8, 0))
            val_lbl = ctk.CTkLabel(card, text="—",
                                   font=ctk.CTkFont(size=16, weight="bold"),
                                   text_color=C["text"])
            val_lbl.pack(anchor="w", padx=10, pady=(2, 0 if sub else 8))
            if sub:
                sub_lbl = ctk.CTkLabel(card, text="",
                                       font=ctk.CTkFont(size=9),
                                       text_color=C["muted"])
                sub_lbl.pack(anchor="w", padx=10, pady=(0, 8))
                return val_lbl, sub_lbl
            return val_lbl

        cards_row = ctk.CTkFrame(parent, fg_color="transparent")
        cards_row.pack(fill="x", padx=10, pady=(10, 6))
        self._pf_card_broker = make_pf_card(cards_row, "BROKER",          "🔌")
        self._pf_card_funds  = make_pf_card(cards_row, "MARGIN GEBUNDEN", "💰")
        self._pf_card_pos    = make_pf_card(cards_row, "POSITIONEN",      "📋")
        self._pf_card_pnl, self._pf_card_pnl_sub = make_pf_card(
            cards_row, "P&L GESAMT", "📈", sub=True)

        # ── Tab-Leiste ────────────────────────────────────────────────────────
        tab_bar = ctk.CTkFrame(parent, fg_color=C["header"], corner_radius=0, height=44)
        tab_bar.pack(fill="x")
        tab_bar.pack_propagate(False)

        for label, key in [("  Positionen  ", "positions"),
                           ("  Chart  ", "chart"),
                           ("  Trades  ", "trades")]:
            btn = ctk.CTkButton(
                tab_bar, text=label, height=44,
                fg_color="transparent", hover_color=C["surface2"],
                text_color=C["muted"], corner_radius=0,
                border_width=0,
                font=ctk.CTkFont(size=12),
                command=lambda k=key: self._show_portfolio_tab(k))
            btn.pack(side="left")
            self._portfolio_tab_refs[key] = btn

        # ── Content-Bereich (drei austauschbare Frames) ───────────────────────
        ctk.CTkFrame(parent, height=2, corner_radius=0,
                     fg_color=C["border"]).pack(fill="x")
        content_area = ctk.CTkFrame(parent, fg_color=C["bg"], corner_radius=0)
        content_area.pack(fill="both", expand=True)

        for key in ["positions", "chart", "trades"]:
            f = ctk.CTkFrame(content_area, fg_color=C["bg"], corner_radius=0)
            self._portfolio_sub_frames[key] = f

        # ── Hilfsfunktion: Zeitraum+Stats-Leiste bauen ────────────────────────
        def build_ctrl_bar(parent, period_refs: dict, lbl_refs: dict):
            bar = ctk.CTkFrame(parent, fg_color=C["surface2"], corner_radius=8)
            bar.pack(fill="x", padx=10, pady=(10, 0))
            pr = ctk.CTkFrame(bar, fg_color="transparent")
            pr.pack(fill="x", padx=8, pady=(8, 4))
            ctk.CTkLabel(pr, text="Zeitraum:", font=ctk.CTkFont(size=11),
                         text_color=C["muted"]).pack(side="left", padx=(0, 8))
            for lbl in ["1W", "1M", "3M", "6M", "Gesamt"]:
                active = lbl == "Gesamt"
                b = ctk.CTkButton(
                    pr, text=lbl, width=46, height=26,
                    fg_color=C["accent"] if active else C["surface"],
                    hover_color="#009e78" if active else C["border"],
                    text_color="#000000" if active else C["text"],
                    font=ctk.CTkFont(size=11),
                    command=lambda l=lbl: self._set_period(l))
                b.pack(side="left", padx=2)
                period_refs[lbl] = b
            ctk.CTkButton(pr, text="↻", width=30, height=26,
                          fg_color=C["surface"], hover_color=C["border"],
                          text_color=C["muted"],
                          command=self._refresh_history).pack(side="right", padx=4)
            ctk.CTkButton(pr, text="IB ↓", width=52, height=26,
                          fg_color=C["surface"], hover_color=C["border"],
                          text_color=C["accent"],
                          font=ctk.CTkFont(size=11, weight="bold"),
                          command=self._flex_fetch_manual).pack(side="right", padx=2)
            sr = ctk.CTkFrame(bar, fg_color="transparent")
            sr.pack(fill="x", padx=10, pady=(0, 8))
            lbl_refs["total"]   = ctk.CTkLabel(sr, text="Gesamt: —",
                font=ctk.CTkFont(size=13, weight="bold"), text_color=C["text"])
            lbl_refs["total"].pack(side="left", padx=(0, 18))
            lbl_refs["trades"]  = ctk.CTkLabel(sr, text="0 Trades",
                font=ctk.CTkFont(size=11), text_color=C["muted"])
            lbl_refs["trades"].pack(side="left", padx=(0, 18))
            lbl_refs["winrate"] = ctk.CTkLabel(sr, text="Win: —",
                font=ctk.CTkFont(size=11), text_color=C["muted"])
            lbl_refs["winrate"].pack(side="left", padx=(0, 18))
            lbl_refs["avg"]     = ctk.CTkLabel(sr, text="⌀ P&L: —",
                font=ctk.CTkFont(size=11), text_color=C["muted"])
            lbl_refs["avg"].pack(side="left")

        # ── Tab 1: Offene Positionen ──────────────────────────────────────────
        pos_frame = self._portfolio_sub_frames["positions"]

        pos_bar = ctk.CTkFrame(pos_frame, fg_color=C["surface2"], corner_radius=8)
        pos_bar.pack(fill="x", padx=10, pady=(10, 0))
        ctk.CTkLabel(pos_bar, text="  OFFENE POSITIONEN",
                     font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=C["accent"]).pack(side="left", padx=6, pady=6)
        self._pos_time_lbl = ctk.CTkLabel(pos_bar, text="",
                                           font=ctk.CTkFont(size=10),
                                           text_color=C["muted"])
        self._pos_time_lbl.pack(side="right", padx=10)

        pos_cols = ctk.CTkFrame(pos_frame, fg_color=C["header"], corner_radius=0)
        pos_cols.pack(fill="x", padx=10, pady=(2, 0))
        for col, w in [("Symbol", 70), ("Typ", 75), ("Exp", 55), ("DTE", 40),
                       ("Short", 60), ("Long", 60),
                       ("Credit", 65), ("TP-Ziel", 60), ("SL-Ziel", 60), ("Akt. P&L", 75), ("Status", 70)]:
            ctk.CTkLabel(pos_cols, text=col, width=w,
                         font=ctk.CTkFont(size=10, weight="bold"),
                         text_color=C["muted"]).pack(side="left", padx=3, pady=4)

        self._pos_scroll = ctk.CTkScrollableFrame(
            pos_frame, fg_color=C["bg"], corner_radius=0,
            border_width=1, border_color=C["border"])
        self._pos_scroll.pack(fill="both", expand=True, padx=10, pady=(0, 8))

        # ── Tab 2: Chart (Zeitraum + Stats + Canvas) ──────────────────────────
        chart_frame = self._portfolio_sub_frames["chart"]
        self._chart_period_btn_refs: dict[str, ctk.CTkButton] = {}
        self._chart_stat_lbl_refs:   dict[str, ctk.CTkLabel]  = {}
        build_ctrl_bar(chart_frame, self._chart_period_btn_refs, self._chart_stat_lbl_refs)

        perf = ctk.CTkFrame(chart_frame, fg_color=C["surface2"], corner_radius=8)
        perf.pack(fill="both", expand=True, padx=10, pady=(6, 10))

        self._chart_canvas = tk.Canvas(perf, bg=C["bg"], highlightthickness=0)
        self._chart_canvas.pack(fill="both", expand=True, padx=8, pady=8)
        self._chart_canvas.bind("<Configure>", lambda e: self._draw_chart(
            getattr(self, '_last_chart_trades', [])))

        # ── Tab 3: Trades (Zeitraum + Stats + Tabelle) ────────────────────────
        hist_frame = self._portfolio_sub_frames["trades"]
        self._period_btn_refs:   dict[str, ctk.CTkButton] = {}
        self._trades_stat_lbl_refs: dict[str, ctk.CTkLabel]  = {}
        build_ctrl_bar(hist_frame, self._period_btn_refs, self._trades_stat_lbl_refs)
        # Haupt-Label-Refs zeigen auf Trades-Tab (Kompatibilität mit _refresh_history)
        self._lbl_total   = self._trades_stat_lbl_refs["total"]
        self._lbl_trades  = self._trades_stat_lbl_refs["trades"]
        self._lbl_winrate = self._trades_stat_lbl_refs["winrate"]
        self._lbl_avg     = self._trades_stat_lbl_refs["avg"]

        hist_hdr = ctk.CTkFrame(hist_frame, fg_color=C["header"], corner_radius=0)
        hist_hdr.pack(fill="x", padx=10, pady=(4, 0))
        for col, w in [("Datum", 130), ("Symbol", 70), ("Typ", 75), ("Expiry", 90),
                       ("Short", 65), ("Long", 65),
                       ("Credit", 70), ("Exit", 70), ("P&L", 75), ("Status", 70)]:
            ctk.CTkLabel(hist_hdr, text=col, width=w,
                         font=ctk.CTkFont(size=11, weight="bold"),
                         text_color=C["accent"]).pack(side="left", padx=3, pady=6)

        self._history_scroll = ctk.CTkScrollableFrame(
            hist_frame, fg_color=C["bg"], corner_radius=0,
            border_width=1, border_color=C["border"])
        self._history_scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # Positionen-Tab als Standard
        self._show_portfolio_tab("positions")

        self._refresh_history()
        self._refresh_positions()
        self._auto_refresh_history()

    def _set_card(self, name: str, **kw):
        """Aktualisiert Dashboard- und Portfolio-Card gleichzeitig."""
        for attr in (f'_card_{name}', f'_pf_card_{name}'):
            w = getattr(self, attr, None)
            if w is not None:
                w.configure(**kw)

    def _show_portfolio_tab(self, key: str):
        for k, f in self._portfolio_sub_frames.items():
            f.pack_forget()
        self._portfolio_sub_frames[key].pack(fill="both", expand=True)
        for k, btn in self._portfolio_tab_refs.items():
            active = k == key
            btn.configure(
                fg_color=C["surface2"] if active else "transparent",
                text_color=C["accent"] if active else C["muted"],
                font=ctk.CTkFont(size=12, weight="bold" if active else "normal"))

    # ── Hilfsmethode: Trades nach Zeitraum filtern ────────────────────────────

    def _filter_trades_by_period(self, trades: list) -> list:
        if self._current_period == "Gesamt":
            return trades
        days = {"1W": 7, "1M": 30, "3M": 90, "6M": 180}.get(self._current_period, 0)
        cutoff = datetime.now() - timedelta(days=days)
        result = []
        for t in trades:
            try:
                closed = datetime.strptime(t.get("closed_at", ""), "%Y-%m-%d %H:%M")
                if closed >= cutoff:
                    result.append(t)
            except Exception:
                pass
        return result

    def _set_period(self, period: str):
        self._current_period = period
        for refs in (self._period_btn_refs,
                     getattr(self, '_chart_period_btn_refs', {})):
            for label, btn in refs.items():
                active = label == period
                btn.configure(
                    fg_color=C["accent"] if active else C["surface"],
                    hover_color="#009e78" if active else C["border"],
                    text_color="#000000" if active else C["text"])
        self._refresh_history()

    # ── P&L-Chart auf Canvas zeichnen ─────────────────────────────────────────

    def _draw_chart(self, trades: list):
        import tkinter as tk
        self._last_chart_trades = trades
        c = self._chart_canvas
        c.update_idletasks()
        w = c.winfo_width() or 500
        h = c.winfo_height() or 95
        c.delete("all")

        if not trades:
            c.create_text(w // 2, h // 2, text="Keine Trades im Zeitraum",
                          fill=C["dim"], font=("Courier", 10))
            return

        sorted_t = sorted(trades, key=lambda t: t.get("closed_at", ""))
        cumulative, running = [], 0.0
        for t in sorted_t:
            running += t.get("pnl", 0)
            cumulative.append(running)

        if len(cumulative) < 1:
            return

        pad = 28
        cw, ch = w - 2 * pad, h - 16
        max_abs = max(abs(v) for v in cumulative) or 1
        zero_y = pad // 2 + ch * max_abs / (2 * max_abs)

        def to_xy(i, val):
            x = pad + (i / max(len(cumulative) - 1, 1)) * cw
            y = (h - pad // 2) - ((val + max_abs) / (2 * max_abs)) * ch
            return x, y

        # Nulllinie
        c.create_line(pad, zero_y, w - pad, zero_y,
                      fill=C["border"], width=1, dash=(4, 4))

        # Linie + Füllfläche
        pts = [to_xy(i, v) for i, v in enumerate(cumulative)]
        if len(pts) >= 2:
            flat = [coord for p in pts for coord in p]
            c.create_line(flat, fill=C["accent"], width=2, smooth=True)

        # Punkte
        for i, (x, y) in enumerate(pts):
            col = "#22c55e" if cumulative[i] >= 0 else "#ef4444"
            c.create_oval(x - 3, y - 3, x + 3, y + 3, fill=col, outline="")

        # Endwert-Label
        final = cumulative[-1]
        sign = "+" if final >= 0 else ""
        col = "#4ade80" if final >= 0 else "#ef4444"
        c.create_text(w - pad + 2, pts[-1][1],
                      text=f"{sign}${final:,.0f}",
                      fill=col, font=("Courier", 9), anchor="w")

        # Gesamt seit Anfang (alle Trades, nicht nur Filter)
        history_file = os.path.join(_BASE, "trade_history.json")
        try:
            with open(history_file) as f:
                all_trades = json.load(f)
            total_all = sum(t.get("pnl", 0) for t in all_trades)
            sign_all = "+" if total_all >= 0 else ""
            c.create_text(pad, 8,
                          text=f"Gesamt seit Start: {sign_all}${total_all:,.0f}",
                          fill=C["muted"], font=("Courier", 9), anchor="w")
        except Exception:
            pass

    # ── Live-Positionen aktualisieren ─────────────────────────────────────────

    def _refresh_positions(self):
        for w in self._pos_scroll.winfo_children():
            w.destroy()

        pos_file = os.path.join(_BASE, "positions.json")
        positions, updated = [], ""
        if os.path.exists(pos_file):
            try:
                with open(pos_file) as f:
                    data = json.load(f)
                positions = data.get("positions", [])
                updated   = data.get("updated", "")
            except Exception:
                pass

        if updated:
            self._pos_time_lbl.configure(text=f"Stand: {updated}  ")

        # ── Metric-Karten aus positions.json befüllen ─────────────────────────
        open_pos = [p for p in positions if p.get("status") != "done"]
        self._set_card('pos',
            text=str(len(open_pos)) if open_pos else "0",
            text_color=C["accent"] if open_pos else C["muted"])

        margin_used = sum(
            max(0, (p.get("short_strike", 0) - p.get("long_strike", 0)
                    - p.get("entry_per_share", 0))) * 100
            for p in open_pos)
        if open_pos:
            self._set_card('funds', text=f"${margin_used:,.0f}", text_color=C["amber"])
        else:
            self._set_card('funds', text="$0", text_color=C["muted"])

        # Unrealized P&L aus positions.json (vom Bot in monitor_exits berechnet)
        upnl_vals = [p.get("unrealized_pnl") for p in open_pos if p.get("unrealized_pnl") is not None]
        self._unrealized_pnl  = sum(upnl_vals)
        self._has_unrealized  = len(upnl_vals) > 0

        def lbl(parent, text, width, color=C["text"]):
            ctk.CTkLabel(parent, text=text, width=width,
                         font=ctk.CTkFont(size=11), text_color=color,
                         anchor="w").pack(side="left", padx=3, pady=4)

        if not positions:
            ctk.CTkLabel(self._pos_scroll,
                         text="  Keine offenen Positionen.",
                         text_color=C["dim"],
                         font=ctk.CTkFont(size=12)).pack(pady=16)
            return

        for p in positions:
            status = p.get("status", "open")
            row_col = "#0d2416" if status == "open" else "#1a1a08"
            row = ctk.CTkFrame(self._pos_scroll, fg_color=row_col, corner_radius=5)
            row.pack(fill="x", padx=4, pady=2)
            lbl(row, p.get("symbol", "–"), 70, C["accent"])
            _ss = p.get("short_strike", 0) or 0
            _ls = p.get("long_strike",  0) or 0
            _typ = "Bull Put" if _ss > _ls else ("Bear Put" if _ls > _ss else "Put Spread")
            lbl(row, _typ, 75, "#a78bfa")
            _exp_raw = p.get("expiry", "–")
            try:
                from datetime import datetime as _dtp
                _exp_fmt = _dtp.strptime(_exp_raw, '%Y-%m-%d').strftime('%d.%b')
            except Exception:
                _exp_fmt = _exp_raw
            lbl(row, _exp_fmt, 55)
            dte = p.get("dte", 0)
            dte_col = "#ef4444" if dte <= 7 else ("#f59e0b" if dte <= 21 else C["text"])
            lbl(row, f"{dte}d", 40, dte_col)
            lbl(row, f"${p.get('short_strike', 0):.0f}", 60)
            lbl(row, f"${p.get('long_strike', 0):.0f}", 60)
            _entry_disp = p.get('entry_per_share', 0) or 0
            lbl(row, f"${_entry_disp*100:.0f}" if _entry_disp > 0 else "—", 65, "#4ade80" if _entry_disp > 0 else C["dim"])
            _tp_disp = p.get('tp_target', 0) or 0
            lbl(row, f"${_tp_disp*100:.0f}" if _tp_disp > 0 else "—", 60, "#60a5fa" if _tp_disp > 0 else C["dim"])
            _sl_disp = p.get('sl_target', 0) or 0
            lbl(row, f"${_sl_disp*100:.0f}" if _sl_disp > 0 else "—", 60, "#f87171" if _sl_disp > 0 else C["dim"])
            upnl = p.get("unrealized_pnl")
            if upnl is not None:
                upnl_col = "#4ade80" if upnl >= 0 else "#ef4444"
                upnl_txt = f"{'+'if upnl>=0 else ''}${upnl:,.0f}"
            else:
                upnl_col, upnl_txt = C["dim"], "—"
            lbl(row, upnl_txt, 75, upnl_col)
            close_reason = p.get("close_reason", "")
            if status == "open":
                status_txt, status_col = "Offen", "#4ade80"
            elif status == "entry_retry":
                _erc = p.get("entry_retry_count", 1)
                status_txt, status_col = f"Entry Retry {_erc}/3", "#f59e0b"
            elif status == "cancelled":
                status_txt, status_col = "Gecancelt", C["dim"]
            elif status == "failed":
                status_txt, status_col = "Fehler", "#ef4444"
            elif status == "expired_otm":
                status_txt, status_col = "Verfall OTM", "#f59e0b"
            elif status == "error":
                status_txt, status_col = "Manuell!", "#ff0000"
            elif status == "exit_retry":
                status_txt, status_col = "Retry…", "#f59e0b"
            elif close_reason == "TP_HIT":
                status_txt, status_col = "TP Hit ✓", "#34d399"
            elif "SL" in close_reason:
                status_txt, status_col = "SL Exit", "#ef4444"
            elif "EXPIRY" in close_reason:
                status_txt, status_col = "Verfall", "#f59e0b"
            elif "DTE" in close_reason:
                status_txt, status_col = "21d Exit", "#f59e0b"
            elif close_reason == "MANUAL_EXIT":
                status_txt, status_col = "Manuell", "#a78bfa"
            elif close_reason == "RETRY_EXIT":
                status_txt, status_col = "Schließt…", "#f59e0b"
            elif status == "closing":
                status_txt, status_col = "Schließt…", "#f59e0b"
            else:
                status_txt, status_col = status or "—", C["dim"]
            lbl(row, status_txt, 70, status_col)

            # Exit-Button: für aktive Positionen und Fehler-/Retry-Status
            if status in ("open", "error", "exit_retry", "entry_retry"):
                sym_ref = p.get("symbol", "")
                def _make_exit_fn(sym):
                    def _do_exit():
                        dlg = ctk.CTkToplevel(self)
                        dlg.title("Position schließen")
                        dlg.geometry("360x150")
                        dlg.resizable(False, False)
                        dlg.configure(fg_color=C["surface"])
                        dlg.grab_set()
                        dlg.lift()
                        ctk.CTkLabel(
                            dlg,
                            text=f"⚠️  {sym}: Position jetzt manuell schließen?\n"
                                 f"Der Bot sendet eine Exit-Order an IB.",
                            font=ctk.CTkFont(size=13, weight="bold"),
                            text_color=C["amber"],
                            justify="center",
                        ).pack(pady=(22, 14))
                        btn_frame = ctk.CTkFrame(dlg, fg_color="transparent")
                        btn_frame.pack()
                        def _confirm(s=sym):
                            dlg.destroy()
                            cmd_file = os.path.join(_BASE, "close_commands.json")
                            try:
                                cmds = []
                                if os.path.exists(cmd_file):
                                    with open(cmd_file) as _f:
                                        cmds = json.load(_f)
                                if s not in cmds:
                                    cmds.append(s)
                                with open(cmd_file, "w") as _f:
                                    json.dump(cmds, _f)
                            except Exception:
                                pass
                        ctk.CTkButton(btn_frame, text="Ja, schließen", width=140, height=34,
                                      fg_color="#dc2626", hover_color="#b91c1c",
                                      command=_confirm).pack(side="left", padx=8)
                        ctk.CTkButton(btn_frame, text="Abbrechen", width=140, height=34,
                                      fg_color=C["surface2"], hover_color=C["header"],
                                      command=dlg.destroy).pack(side="left", padx=8)
                    return _do_exit
                ctk.CTkButton(
                    row, text="✕ Exit", width=72, height=22,
                    fg_color="#7f1d1d", hover_color="#991b1b",
                    text_color="white", font=ctk.CTkFont(size=10, weight="bold"),
                    command=_make_exit_fn(sym_ref)
                ).pack(side="left", padx=(4, 2), pady=3)

    # ── Trade-History aktualisieren ───────────────────────────────────────────

    def _refresh_history(self):
        for w in self._history_scroll.winfo_children():
            w.destroy()

        all_trades = self._load_trades()
        trades = self._filter_trades_by_period(all_trades)

        # Stats aktualisieren
        # (t.get(key, default) greift nur wenn der Key fehlt — "entry_unknown"-Trades
        # aus bot.py speichern 'pnl' explizit als None, daher zusätzlich "or 0")
        total_pnl = sum(t.get("pnl", 0) or 0 for t in trades)
        wins = sum(1 for t in trades if (t.get("pnl", 0) or 0) > 0)
        win_rate = (wins / len(trades) * 100) if trades else 0
        avg_pnl = (total_pnl / len(trades)) if trades else 0
        pnl_col = "#4ade80" if total_pnl >= 0 else "#ef4444"
        sign = "+" if total_pnl >= 0 else ""

        _stat_vals = {
            "total":   (f"Gesamt: {sign}${total_pnl:,.0f}", pnl_col),
            "trades":  (f"{len(trades)} Trades", None),
            "winrate": (f"Win: {win_rate:.0f}%" if trades else "Win: —", None),
            "avg":     (f"⌀ ${avg_pnl:+.0f}" if trades else "⌀ P&L: —", None),
        }
        for refs in (self._trades_stat_lbl_refs,
                     getattr(self, '_chart_stat_lbl_refs', {})):
            for key, (txt, col) in _stat_vals.items():
                lbl = refs.get(key)
                if lbl:
                    kw = {"text": txt}
                    if col:
                        kw["text_color"] = col
                    lbl.configure(**kw)

        self._draw_chart(trades)

        # P&L-Card: Realisiert (history.json) + Unrealisiert (positions.json)
        total_real   = sum(t.get("pnl", 0) for t in all_trades)
        unrealized   = getattr(self, '_unrealized_pnl', 0.0)
        has_unreal   = getattr(self, '_has_unrealized', False)
        total_combined = total_real + unrealized

        sign_c = "+" if total_combined >= 0 else ""
        col_c  = "#4ade80" if total_combined >= 0 else "#ef4444"
        self._set_card('pnl', text=f"{sign_c}${total_combined:,.0f}", text_color=col_c)

        if has_unreal:
            sign_r = "+" if total_real >= 0 else ""
            sign_u = "+" if unrealized >= 0 else ""
            self._set_card('pnl_sub',
                text=f"Real: {sign_r}${total_real:,.0f}  |  Offen: {sign_u}${unrealized:,.0f}",
                text_color=C["muted"])
        else:
            sign_r = "+" if total_real >= 0 else ""
            self._set_card('pnl_sub',
                text=f"Real: {sign_r}${total_real:,.0f}  |  Offen: —",
                text_color=C["muted"])

        if not trades:
            ctk.CTkLabel(self._history_scroll,
                         text="Keine abgeschlossenen Trades im gewählten Zeitraum.",
                         text_color=C["dim"],
                         font=ctk.CTkFont(size=12)).pack(pady=24)
            return

        def lbl(parent, text, width, color=C["text"]):
            ctk.CTkLabel(parent, text=text, width=width,
                         font=ctk.CTkFont(size=11), text_color=color,
                         anchor="w").pack(side="left", padx=3, pady=5)

        for t in reversed(trades):
            pnl = t.get("pnl", 0) or 0
            row_col = "#0d2b1a" if pnl > 0 else ("#2b0d0d" if pnl < 0 else C["surface2"])
            row = ctk.CTkFrame(self._history_scroll, fg_color=row_col, corner_radius=5)
            row.pack(fill="x", padx=4, pady=2)
            lbl(row, t.get("closed_at", "–"), 130)
            lbl(row, t.get("symbol", "–"), 70, C["accent"])
            _tss = t.get("short_strike", 0) or 0
            _tls = t.get("long_strike",  0) or 0
            _ttyp = "Bull Put" if _tss > _tls else ("Bear Put" if _tls > _tss else "Put Spread")
            lbl(row, _ttyp, 75, "#a78bfa")
            lbl(row, t.get("expiry", "–"), 90)
            lbl(row, f"${_tss:.0f}", 65)
            lbl(row, f"${_tls:.0f}", 65)
            _ep = t.get('entry_per_share')
            _xp = t.get('exit_per_share')
            lbl(row, f"${_ep:.2f}" if _ep is not None else "–", 70, "#4ade80")
            lbl(row, f"${_xp:.2f}" if _xp is not None else "–", 70, "#f87171")
            pnl_str = f"{'+'if pnl>=0 else ''}${pnl:,.0f}"
            lbl(row, pnl_str, 75, "#4ade80" if pnl >= 0 else "#ef4444")
            status       = t.get("status", "–")
            close_reason = t.get("close_reason", "")
            entry_h      = t.get("entry_per_share") or 0
            pnl_h        = t.get("pnl", 0) or 0
            pnl_pct_h    = round(pnl_h / (entry_h * 100) * 100) if entry_h > 0 else 0
            pct_sign     = "+" if pnl_pct_h >= 0 else ""
            if status == "expired_otm":
                status_txt, status_col = "Verfallen", "#4ade80"
            elif close_reason == "TP_HIT":
                status_txt = f"TP {pct_sign}{pnl_pct_h:.0f}%"
                status_col = "#4ade80"
            elif "SL" in close_reason:
                status_txt = f"SL {pct_sign}{pnl_pct_h:.0f}%"
                status_col = "#ef4444"
            elif any(x in close_reason for x in ("DTE", "EXPIRY", "RETRY")):
                status_txt = f"DTE {pct_sign}{pnl_pct_h:.0f}%"
                status_col = "#f59e0b"
            elif close_reason == "MANUAL_EXIT":
                status_txt = f"Manuell {pct_sign}{pnl_pct_h:.0f}%"
                status_col = "#a78bfa"
            elif pnl_h >= 0:
                status_txt, status_col = f"+{pnl_pct_h:.0f}%", "#4ade80"
            else:
                status_txt, status_col = f"{pnl_pct_h:.0f}%", "#ef4444"
            lbl(row, status_txt, 80, status_col)

    # ── IB Flex: direkt aus IB laden ─────────────────────────────────────────

    def _flex_fetch_manual(self):
        """Button 'IB ↓': Flex im Hintergrund abrufen, dann Trades-Tab refreshen."""
        cfg = self.cfg
        if not (cfg.get("flex_enabled") and cfg.get("flex_token") and cfg.get("flex_query_id")):
            self._save_lbl.configure(
                text="⚠  Flex nicht konfiguriert — Einstellungen → IB Flex Web Service",
                text_color=C["amber"])
            self.after(4000, lambda: self._save_lbl.configure(text=""))
            return
        threading.Thread(target=self._flex_fetch_bg, daemon=True).start()

    def _flex_fetch_bg(self):
        """Hintergrund-Thread: Flex-API abrufen, flex_cache.json schreiben, UI aktualisieren."""
        import time as _t, xml.etree.ElementTree as _ET
        self.after(0, lambda: self._save_lbl.configure(
            text="  🔄  Lade Trade-Historie von IB Flex...", text_color=C["accent2"]))

        FLEX_BASE = "https://gdcdyn.interactivebrokers.com/Universal/servlet/FlexStatementService"
        token = str(self.cfg.get("flex_token", "")).strip()
        qid   = str(self.cfg.get("flex_query_id", "")).strip()

        def _get(url):
            req = urllib.request.Request(url, headers={"User-Agent": "bot-flex/1.0"})
            with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as r:
                return r.read().decode("utf-8", "replace")

        try:
            r1 = _get(f"{FLEX_BASE}.SendRequest?t={token}&q={qid}&v=3")
            root = _ET.fromstring(r1)
            if (root.findtext("Status") or "").strip() != "Success":
                err = f"{root.findtext('ErrorCode') or ''} {root.findtext('ErrorMessage') or ''}".strip()
                self.after(0, lambda e=err: self._save_lbl.configure(
                    text=f"  ❌  Flex Fehler: {e}", text_color=C["red"]))
                return
            ref  = (root.findtext("ReferenceCode") or "").strip()
            base = (root.findtext("Url") or f"{FLEX_BASE}.GetStatement").strip()

            stmt = None
            for _ in range(12):
                _t.sleep(3)
                s = _get(f"{base}?t={token}&q={ref}&v=3")
                if "<FlexQueryResponse" in s:
                    stmt = s
                    break
            if not stmt:
                self.after(0, lambda: self._save_lbl.configure(
                    text="  ❌  Flex: Timeout beim Abrufen", text_color=C["red"]))
                return

            sroot  = _ET.fromstring(stmt)
            groups: dict = {}
            for tr in sroot.iter("Trade"):
                if tr.get("assetCategory") != "OPT" or \
                   (tr.get("putCall") or "").upper() not in ("P", "PUT"):
                    continue
                try:
                    strike = float(tr.get("strike") or 0)
                    qty    = float(tr.get("quantity") or 0)
                    cash   = float(tr.get("proceeds") or 0) + float(tr.get("ibCommission") or 0)
                except (TypeError, ValueError):
                    continue
                und = tr.get("underlyingSymbol") or tr.get("symbol") or ""
                exp = (tr.get("expiry") or "")[:8]
                if not und or not exp:
                    continue
                when = (tr.get("dateTime") or tr.get("tradeDate") or "").replace("T", " ")
                g = groups.setdefault((und, exp), {"cash": 0.0, "legs": {}, "last": "", "n": 0,
                                                    "buysell": []})
                g["cash"] += cash
                g["legs"][strike] = g["legs"].get(strike, 0.0) + qty
                g["n"] += 1
                if str(when) > g["last"]:
                    g["last"] = str(when)

            flex_trades = []
            for (und, exp), g in groups.items():
                if g["n"] == 0 or any(abs(q) > 1e-6 for q in g["legs"].values()):
                    continue
                strikes = sorted(g["legs"].keys())
                exp_fmt = f"{exp[:4]}-{exp[4:6]}-{exp[6:8]}" if len(exp) == 8 else exp
                when = g["last"]
                try:
                    d = str(when).replace(";", " ")
                    if len(d) >= 8 and d[:8].isdigit():
                        when = (f"{d[:4]}-{d[4:6]}-{d[6:8]}"
                                + (f" {d[9:11]}:{d[11:13]}" if len(d) >= 13 else ""))
                except Exception:
                    pass
                flex_trades.append({
                    "symbol":          und,
                    "expiry":          exp_fmt,
                    "short_strike":    strikes[-1] if strikes else 0,
                    "long_strike":     strikes[0]  if strikes else 0,
                    "entry_per_share": None,
                    "exit_per_share":  None,
                    "pnl":             round(g["cash"], 2),
                    "entry_unknown":   False,
                    "status":          "reconciled",
                    "close_reason":    "flex",
                    "closed_at":       when,
                    "source":          "flex",
                })

            cache_path = os.path.join(_BASE, "flex_cache.json")
            with open(cache_path, "w") as _f:
                json.dump(flex_trades, _f, indent=2)

            n = len(flex_trades)
            self.after(0, lambda: self._save_lbl.configure(
                text=f"  ✅  {n} geschlossene Spread(s) von IB geladen", text_color=C["green"]))
            self.after(0, self._refresh_history)
            self.after(5000, lambda: self._save_lbl.configure(text=""))

        except Exception as e:
            self.after(0, lambda err=str(e): self._save_lbl.configure(
                text=f"  ❌  Flex: {err}", text_color=C["red"]))

    def _load_trades(self) -> list:
        """Ladet Trade-Historie: Flex-Cache (IB) hat Vorrang, trade_history.json als Ergänzung."""
        flex_cache = os.path.join(_BASE, "flex_cache.json")
        local_file = os.path.join(_BASE, "trade_history.json")

        flex_trades: list = []
        if os.path.exists(flex_cache):
            try:
                with open(flex_cache) as f:
                    flex_trades = json.load(f)
            except Exception:
                pass

        local_trades: list = []
        if os.path.exists(local_file):
            try:
                with open(local_file) as f:
                    local_trades = json.load(f)
            except Exception:
                pass

        if not flex_trades:
            return local_trades

        # Flex ist primär — lokale Trades ergänzen nur wenn nicht in Flex vorhanden
        def _key(t):
            exp = str(t.get("expiry", "")).replace("-", "")[:8]
            return (t.get("symbol", ""), exp)

        flex_keys = {_key(t) for t in flex_trades}
        merged = list(flex_trades)
        for t in local_trades:
            if _key(t) not in flex_keys:
                merged.append(t)
        return merged

    # ── Auto-Refresh alle 15s ─────────────────────────────────────────────────

    def _auto_refresh_history(self):
        try:
            self._refresh_positions()
            self._refresh_history()
        except Exception:
            pass
        self.after(15000, self._auto_refresh_history)

    # ── Settings tab ─────────────────────────────────────────────────────────

    def _build_settings(self, parent):
        parent.configure(fg_color=C["surface"])

        # ── Sicherer-Modus Header ─────────────────────────────────────────────
        self._safe_mode_var = ctk.BooleanVar()
        self._safe_mode_var.set(False)   # explizit nach Erstellung setzen (Windows-CTk Bug)
        self._input_widgets: list = []

        safe_bar = ctk.CTkFrame(parent, fg_color=C["surface2"],
                                corner_radius=0, height=44)
        safe_bar.pack(fill="x")
        safe_bar.pack_propagate(False)

        self._safe_mode_lbl = ctk.CTkLabel(
            safe_bar,
            text="🔓  Einstellungen bearbeitbar",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=C["green"])
        self._safe_mode_lbl.pack(side="left", padx=14)

        ctk.CTkCheckBox(safe_bar, text="Sicherer Modus",
                        variable=self._safe_mode_var,
                        font=ctk.CTkFont(size=11),
                        text_color=C["muted"],
                        fg_color=C["amber"], hover_color="#b45309",
                        checkmark_color="#000000",
                        command=self._apply_safe_mode).pack(side="right", padx=16)

        # ── Scroll-Bereich ────────────────────────────────────────────────────
        scroll = ctk.CTkScrollableFrame(parent, fg_color=C["surface"])
        scroll.pack(fill="both", expand=True, padx=0, pady=0)
        scroll.columnconfigure(0, weight=0)
        scroll.columnconfigure(1, weight=0)
        scroll.columnconfigure(2, weight=1)
        self._settings_scroll = scroll   # ref für scroll-binding

        self._fields = {}
        self._row = 0

        def section(title):
            if self._row > 0:
                ctk.CTkFrame(scroll, height=1, fg_color=C["border"]).grid(
                    row=self._row, column=0, columnspan=3,
                    sticky="ew", padx=4, pady=(14, 0))
                self._row += 1
            lbl = ctk.CTkLabel(scroll, text=f"  {title}",
                         font=ctk.CTkFont(size=11, weight="bold"),
                         text_color=C["accent"], anchor="w",
                         fg_color=C["surface2"], corner_radius=4)
            lbl.grid(row=self._row, column=0, columnspan=3,
                     sticky="ew", pady=(10, 6), padx=0, ipady=4)
            self._row += 1

        def field(label, key, width=130, tip=""):
            ctk.CTkLabel(scroll, text=label, anchor="w",
                         font=ctk.CTkFont(size=12),
                         text_color=C["text"]).grid(
                row=self._row, column=0, sticky="w", padx=(10, 16), pady=3)
            e = ctk.CTkEntry(scroll, width=width,
                             font=ctk.CTkFont(family="Courier", size=12),
                             fg_color=C["bg"], border_color=C["border"],
                             text_color=C["text"])
            e.insert(0, str(self.cfg.get(key, "")))
            e.grid(row=self._row, column=1, sticky="w", pady=3)
            if tip:
                ctk.CTkLabel(scroll, text=tip, text_color=C["muted"],
                             font=ctk.CTkFont(size=11), anchor="w").grid(
                    row=self._row, column=2, sticky="w", padx=10)
            self._fields[key] = e
            self._input_widgets.append(e)
            self._row += 1

        def port_field(label, key):
            ctk.CTkLabel(scroll, text=label, anchor="w",
                         font=ctk.CTkFont(size=12)).grid(
                row=self._row, column=0, sticky="w", padx=(6, 16), pady=3)
            options = [
                "7496  (TWS Live Trading)",
                "7497  (TWS Paper Trading)",
                "4001  (IB Gateway Live)",
                "4002  (IB Gateway Paper)",
            ]
            cur = str(self.cfg.get(key, 7496))
            default = next((o for o in options if o.startswith(cur)), options[0])
            var = ctk.StringVar(value=default)
            m = ctk.CTkOptionMenu(scroll, values=options, variable=var, width=230,
                                  font=ctk.CTkFont(size=12))
            m.grid(row=self._row, column=1, columnspan=2, sticky="w", pady=3)
            self._fields[key] = m
            self._input_widgets.append(m)
            self._row += 1

        def toggle_field(label, key):
            ctk.CTkLabel(scroll, text=label, anchor="w",
                         font=ctk.CTkFont(size=12)).grid(
                row=self._row, column=0, sticky="w", padx=(6, 16), pady=3)
            var = ctk.BooleanVar(value=bool(self.cfg.get(key, True)))
            sw = ctk.CTkSwitch(scroll, text="", variable=var,
                               onvalue=True, offvalue=False)
            sw.grid(row=self._row, column=1, sticky="w", pady=3)
            self._fields[key] = var
            self._input_widgets.append(sw)
            self._row += 1

        section("IB Verbindung")
        field("Host",           "ib_host",    tip="Normalerweise 127.0.0.1 — nicht ändern")
        port_field("Port",      "ib_port")
        field("Account-Nummer", "ib_account", width=160,
              tip="z.B. U1234567")

        section("Risiko-Management")
        field("Max. gleichzeitige Positionen",  "max_positions",       tip="Empfohlen: 4 (IB Combo-Limit)")
        field("Max. Positionen pro Sektor",     "max_per_sector",      tip="Verhindert Klumpenrisiko (empfohlen: 2)")
        field("Min. Kapitalreserve ($)",         "min_available_funds", tip="Kein neuer Trade wenn Konto darunter fällt")
        field("Max. Tagesverlust ($)",           "max_daily_loss",      tip="Kill-Switch: kein neuer Trade wenn Tages-P&L unter diesen Wert fällt (0 = deaktiviert)")

        section("Strategie")
        field("Min. Implied Volatility (IV)",   "min_vola",        tip="0.28 = 28%  — IV-Filter für genug Prämie")
        field("OTM-Abstand Short Strike",       "abstand_y",       tip="0.10 = 10% unter aktuellem Kurs")
        field("Min. Credit pro Kontrakt ($)",   "min_credit",      tip="Empfohlen: 70–100 $")
        field("Credit Score-Normierung (%)",   "min_credit_pct",  tip="0.18 = 18% — nur für Score-Berechnung, kein Hard-Gate")
        field("Min. Risk/Reward Ratio",         "min_risk_reward", tip="0.20 = Prämie ≥ 20% des max. Risikos")
        field("Max. Delta Short-Put",           "max_delta",       tip="0.28 = Short-Put max. 28% Ausübungswahrsch.")
        field("Min. Score (Entry-Schwelle)",    "entry_threshold", tip="0.60 = nur Trades mit Score ≥ 0.60 | höher = selektiver, weniger Trades")
        field("Scan-Intervall (Sekunden)",      "scan_intervall",  tip="Alle X Sekunden neu scannen")

        section("Exit-Regeln")
        field("Take-Profit (%)",   "take_profit_pct", tip="0.50 = schließen wenn 50% des Credits verdient")
        field("Stop-Loss Faktor",  "stop_loss_mult",  tip="2.0 = schließen wenn Verlust = 2× Credit")
        field("DTE-Exit (Tage)",   "dte_exit",        tip="Schließen wenn ≤ X Tage bis Verfall (Gamma-Schutz)")

        section("Automation")
        toggle_field("Auto-Trade — Orders automatisch platzieren", "auto_trade")

        section("IB Flex Web Service  (Trade-Historie)")
        toggle_field("Flex Reconcile aktivieren", "flex_enabled")
        field("Flex Token",    "flex_token",    width=320,
              tip="clientam.com → Einstellungen → Flex Web Service → Token generieren")
        field("Flex Query-ID", "flex_query_id", width=160,
              tip="Aus clientam.com — Query muss Trades (OPT, Puts) enthalten")

        section("Verbindungs-Wächter & Gateway-Neustart")
        field("Gateway Auto-Restart-Zeit", "gateway_restart_time", width=100,
              tip="HH:MM, z.B. 11:45 — leer = aus. In diesem Fenster erwartet der Bot den "
                  "täglichen Gateway-Neustart und loggt den kurzen Abriss nicht als Fehler.")
        field("Restart-Kulanzfenster (Min)", "gateway_restart_window_min", width=80,
              tip="Default 5 — wie lange ab der Restart-Zeit kein Fehler geloggt wird")

        # ── Buttons ───────────────────────────────────────────────────────────
        btn_row = ctk.CTkFrame(scroll, fg_color="transparent")
        btn_row.grid(row=self._row, column=0, columnspan=3,
                     sticky="w", padx=6, pady=(20, 4))
        self._row += 1

        self._save_btn = ctk.CTkButton(
            btn_row, text="  SPEICHERN  ", height=42,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=C["accent"], hover_color="#009e78",
            text_color="#000000", corner_radius=8,
            command=self._save_settings)
        self._save_btn.pack(side="left", padx=(0, 8))
        self._input_widgets.append(self._save_btn)

        self._reset_btn = ctk.CTkButton(
            btn_row, text="↩  Standardwerte", height=42,
            font=ctk.CTkFont(size=12),
            fg_color=C["surface"], hover_color=C["border"],
            text_color=C["muted"], corner_radius=8,
            command=self._reset_to_defaults)
        self._reset_btn.pack(side="left")
        self._input_widgets.append(self._reset_btn)

        self._save_lbl = ctk.CTkLabel(scroll, text="",
                                      font=ctk.CTkFont(size=12))
        self._save_lbl.grid(row=self._row, column=0, columnspan=3,
                            sticky="w", padx=6)

        # Scroll-Events binden (nach Render-Zyklus)
        self.after(100, self._bind_settings_scroll)

    def _bind_settings_scroll(self):
        """Bindet Mausrad-Events an alle Kind-Widgets der Settings-ScrollFrame (macOS fix)."""
        try:
            canvas = self._settings_scroll._parent_canvas

            def _on_scroll(e):
                canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")

            def _bind_recursive(w):
                w.bind("<MouseWheel>", _on_scroll, add="+")
                for child in w.winfo_children():
                    _bind_recursive(child)

            _bind_recursive(self._settings_scroll)
        except Exception:
            pass

    # ── Guide tab ─────────────────────────────────────────────────────────────

    def _build_guide(self, parent):
        parent.configure(fg_color=C["surface"])
        box = ctk.CTkTextbox(
            parent, font=ctk.CTkFont(family="Courier", size=12),
            wrap="word", state="normal",
            fg_color=C["bg"], text_color="#7ca4c0",
            corner_radius=8, border_width=1, border_color=C["border"])
        box.pack(fill="both", expand=True, padx=10, pady=10)
        box.insert("1.0", IB_SETUP_TEXT)
        box.configure(state="disabled")

    # ── Auto-Updater ──────────────────────────────────────────────────────────

    def _update_bar_set(self, text: str, color: str, progress: float = -1):
        """Zeigt Text im Update-Banner. progress 0–1 zeigt Fortschrittsbalken."""
        for w in self._update_bar.winfo_children():
            w.destroy()
        self._update_bar.configure(height=36)
        ctk.CTkLabel(
            self._update_bar, text=text,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=color,
        ).pack(side="left", padx=14, pady=6)
        if 0 <= progress <= 1:
            pb = ctk.CTkProgressBar(self._update_bar, width=180, height=8,
                                    progress_color=color,
                                    fg_color=C["surface2"])
            pb.set(progress)
            pb.pack(side="left", padx=(0, 12), pady=14)

    def _update_bar_hide(self):
        """Blendet den Update-Banner aus."""
        for w in self._update_bar.winfo_children():
            w.destroy()
        self._update_bar.configure(height=0)

    def _check_for_updates(self):
        """Hintergrund-Thread: prüft GitHub auf neue Version."""
        if "DEIN_USERNAME" in UPDATE_BASE_URL:
            return
        try:
            self.after(0, lambda: self._update_bar_set(
                "  🔄  Prüfe auf Updates...", "#7dd3fc"))

            req = urllib.request.Request(
                f"{UPDATE_BASE_URL}/version.txt",
                headers={"User-Agent": "BotLauncher"})
            with urllib.request.urlopen(req, timeout=8, context=_ssl_context()) as r:
                remote = r.read().decode().strip()

            if remote == VERSION:
                self.after(0, lambda: self._update_bar_set(
                    f"  ✅  v{VERSION} — Aktuell", "#4ade80"))
                self.after(4000, lambda: self.after(0, self._update_bar_hide))
                return

            # Update gefunden — auto-download oder Dialog?
            prefs = _load_prefs()
            if prefs.get("auto_update"):
                self._download_update(remote)   # bereits im BG-Thread
            else:
                self.after(0, lambda r=remote: self._show_update_dialog(r))

        except Exception as e:
            err_str = str(e)
            self.after(0, lambda: self._update_bar_set(
                f"  ❌  Update-Prüfung fehlgeschlagen: {err_str}", "#f87171"))
            self.after(10000, lambda: self.after(0, self._update_bar_hide))

    def _show_update_dialog(self, remote: str):
        """Zeigt Update-Dialog (Main-Thread). Startet Download wenn bestätigt."""
        self._update_bar_hide()

        def on_result(do_update: bool, always_auto: bool):
            if always_auto:
                prefs = _load_prefs()
                prefs["auto_update"] = True
                _save_prefs(prefs)
            if do_update:
                threading.Thread(
                    target=self._download_update, args=(remote,), daemon=True).start()

        UpdateDialog(self, VERSION, remote, on_result)

    def _download_update(self, remote: str):
        """Lädt Update-Dateien herunter (Hintergrund-Thread)."""
        _CORE = {"bot.py", "launcher.py", "version.txt"}
        errors = []
        core_ok = True
        total = len(UPDATE_FILES)
        for idx, filename in enumerate(UPDATE_FILES):
            prog = idx / total
            self.after(0, lambda t=f"  ⬇️  Update v{remote}  ({filename})", p=prog:
                       self._update_bar_set(t, "#7dd3fc", progress=p))
            try:
                r2 = urllib.request.Request(
                    f"{UPDATE_BASE_URL}/{filename}",
                    headers={"User-Agent": "BotLauncher"})
                with urllib.request.urlopen(r2, timeout=15, context=_ssl_context()) as resp:
                    content = resp.read()
                dest = os.path.join(_BASE, filename)
                if os.path.exists(dest):
                    shutil.copy2(dest, dest + ".bak")
                with open(dest, "wb") as f:
                    f.write(content)
                if sys.platform == "darwin":
                    try:
                        subprocess.run(
                            ["xattr", "-d", "com.apple.quarantine", dest],
                            capture_output=True, check=False)
                    except Exception:
                        pass
            except Exception as e:
                errors.append(f"{filename}: {e}")
                if filename in _CORE:
                    core_ok = False

        if not core_ok:
            err_msg = errors[0]
            self.after(0, lambda: self._update_bar_set(
                f"  ❌  Download fehlgeschlagen: {err_msg}", "#f87171"))
            self.after(10000, lambda: self.after(0, self._update_bar_hide))
            return
        if errors:
            # Nebendateien fehlgeschlagen — trotzdem starten (Kerndateien ok)
            pass
        else:
            self.after(0, lambda: self._update_bar_set(
                f"  ✅  Update v{remote} installiert — startet neu...",
                "#4ade80", progress=1.0))
            self.after(2500, lambda: self.after(0, self._restart_app))

    # ── Bot-Steuerung ─────────────────────────────────────────────────────────

    def _save_settings(self):
        try:
            for key, widget in self._fields.items():
                if isinstance(widget, ctk.BooleanVar):
                    self.cfg[key] = widget.get()
                elif isinstance(widget, ctk.CTkOptionMenu):
                    self.cfg[key] = int(widget.get().split()[0])
                else:
                    raw = widget.get().strip()
                    if key == "gateway_restart_time":
                        if raw:
                            parts = raw.split(":")
                            if len(parts) != 2 or not all(p.isdigit() for p in parts):
                                raise ValueError("Gateway Auto-Restart-Zeit muss HH:MM sein (z.B. 11:45) oder leer")
                            h, m = int(parts[0]), int(parts[1])
                            if not (0 <= h <= 23 and 0 <= m <= 59):
                                raise ValueError("Gateway Auto-Restart-Zeit muss zwischen 00:00 und 23:59 liegen")
                            self.cfg[key] = f"{h:02d}:{m:02d}"
                        else:
                            self.cfg[key] = ""
                    elif key in ("ib_host", "ib_account", "flex_token", "flex_query_id"):
                        self.cfg[key] = raw
                    elif key in ("max_positions", "max_per_sector",
                                 "min_available_funds", "scan_intervall",
                                 "dte_exit", "min_credit", "max_daily_loss",
                                 "gateway_restart_window_min"):
                        self.cfg[key] = int(raw) if raw else DEFAULT_CONFIG.get(key, 0)
                    else:
                        self.cfg[key] = float(raw) if raw else DEFAULT_CONFIG.get(key, 0.0)
            save_config(self.cfg)
            self._save_lbl.configure(text="✅  Einstellungen gespeichert!", text_color="#4ade80")
            self.after(3000, lambda: self._save_lbl.configure(text=""))
        except ValueError as e:
            self._save_lbl.configure(text=f"❌  Fehler: {e}", text_color="#f87171")

    def _apply_safe_mode(self):
        """Sperrt oder entsperrt alle Einstellungsfelder."""
        locked = self._safe_mode_var.get()
        state  = "disabled" if locked else "normal"
        for w in self._input_widgets:
            try:
                w.configure(state=state)
                # CTkEntry explizit ausgrauen (customtkinter zeigt sonst weißen Text)
                if isinstance(w, ctk.CTkEntry):
                    w.configure(text_color=C["muted"] if locked else C["text"],
                                border_color=C["border"] if locked else C["border"])
            except Exception:
                pass
        if locked:
            self._safe_mode_lbl.configure(
                text="🔒  Sicherer Modus — Einstellungen gesperrt",
                text_color=C["amber"])
        else:
            self._safe_mode_lbl.configure(
                text="🔓  Einstellungen bearbeitbar",
                text_color=C["green"])

    def _reset_to_defaults(self):
        """Füllt alle Einstellungsfelder mit Standardwerten (ohne Speichern)."""
        _port_options = [
            "7496  (TWS Live Trading)",
            "7497  (TWS Paper Trading)",
            "4001  (IB Gateway Live)",
            "4002  (IB Gateway Paper)",
        ]
        for key, widget in self._fields.items():
            val = DEFAULT_CONFIG.get(key)
            if val is None:
                continue
            if isinstance(widget, ctk.BooleanVar):
                widget.set(bool(val))
            elif isinstance(widget, ctk.CTkOptionMenu):
                default = next(
                    (o for o in _port_options if o.startswith(str(val))),
                    _port_options[0])
                widget.set(default)
            else:
                widget.delete(0, "end")
                widget.insert(0, str(val))
        self._save_lbl.configure(
            text="↩  Standardwerte geladen — klicke SPEICHERN zum Übernehmen",
            text_color=C["amber"])
        self.after(4000, lambda: self._save_lbl.configure(text=""))

    def _check_tws(self) -> bool:
        """Prüft ob TWS / IB Gateway auf dem konfigurierten Port erreichbar ist."""
        host = self.cfg.get("ib_host", "127.0.0.1")
        port = int(self.cfg.get("ib_port", 7496))
        try:
            with socket.create_connection((host, port), timeout=2):
                return True
        except (socket.timeout, ConnectionRefusedError, OSError):
            return False

    def _start_bot(self):
        if self._running:
            return
        if not self.cfg.get("ib_account", "").strip():
            self._log_append(
                "⚠  Bitte zuerst die Account-Nummer in den Einstellungen eintragen!\n"
                "   (Tab 'Einstellungen' → Account-Nummer → Speichern)\n\n")
            return
        port = self.cfg.get("ib_port", 7496)
        host = self.cfg.get("ib_host", "127.0.0.1")
        if not self._check_tws():
            self._log_append(
                f"⚠  TWS / IB Gateway nicht gefunden auf {host}:{port}\n"
                f"   → Bitte TWS starten, einloggen und API aktivieren.\n"
                f"   → Dann Bot erneut starten.\n\n")
            return
        save_config(self.cfg)
        self._running     = True
        self._start_time  = datetime.now()
        self._status_dot.configure(text="⬤  BOT LÄUFT", text_color=C["green"])
        self._sb_broker_lbl.configure(text="🟡  Broker: Verbinde...",
                                       text_color=C["amber"])
        self._start_btn.configure(state="disabled")
        self._stop_btn.configure(
            state="normal", text_color=C["red"],
            border_color=C["red"])
        self._log_append(f"[{datetime.now():%H:%M:%S}]  Bot wird gestartet...\n")
        self._stop_event = threading.Event()
        self._bot_thread = threading.Thread(target=self._run_bot_thread, daemon=True)
        self._bot_thread.start()
        self._pulse()
        self._tick_uptime()

    def _run_bot_thread(self):
        try:
            # Priorität: AppSupport (heruntergeladen) → Bundle (eingebaut) → Import
            bot_file = os.path.join(_BASE, "bot.py")
            if not os.path.exists(bot_file) and _BASE != _BUNDLE_BASE:
                bot_file = os.path.join(_BUNDLE_BASE, "bot.py")
            if os.path.exists(bot_file):
                import importlib.util
                spec = importlib.util.spec_from_file_location("bot", bot_file)
                _bot = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(_bot)
            else:
                import bot as _bot
            _bot._log_queue = self._queue
            asyncio.run(_bot.run_bot(self._stop_event))
        except Exception as e:
            self._queue.put(f"❌  Bot-Fehler: {e}\n")
        finally:
            self._queue.put(None)

    def _stop_bot(self):
        if not self._running or self._stop_event is None:
            return
        self._intentional_stop = True
        self._log_append(f"[{datetime.now():%H:%M:%S}]  Stoppe Bot...\n")
        self._stop_event.set()

    def _poll_queue(self):
        try:
            while True:
                item = self._queue.get_nowait()
                if item is None:
                    self._on_bot_stopped()
                else:
                    self._log_append(item)
                    self._parse_status(item)
        except queue_module.Empty:
            pass
        self.after(100, self._poll_queue)

    def _parse_status(self, text: str):
        """Live-Status aus Log-Meldungen extrahieren und Karten aktualisieren."""
        import re
        # Broker-Verbindung
        tl = text.lower()
        if any(k in tl for k in ("verbunden", "connected", "ib-verbindung hergestellt")):
            self._sb_broker_lbl.configure(text="🟢  Broker: Verbunden",
                                           text_color=C["green"])
            self._set_card('broker', text="Verbunden", text_color=C["green"])
        elif any(k in tl for k in ("getrennt", "disconnect", "timeout auf port",
                                   "connection refused")):
            self._sb_broker_lbl.configure(text="🔴  Broker: Getrennt",
                                           text_color=C["red"])
            self._set_card('broker', text="Getrennt", text_color=C["red"])
        # Verfügbare Mittel → nur Sidebar-Label (Karten werden aus positions.json befüllt)
        m = re.search(r'Verfügbare Mittel:\s*\$([\d,]+)', text)
        if m:
            self._sb_funds_lbl.configure(text=f"${m.group(1)}")

    def _pulse(self):
        if not self._running:
            return
        self._pulse_state = not self._pulse_state
        color = C["green2"] if self._pulse_state else C["green"]
        self._status_dot.configure(text_color=color)
        self.after(700, self._pulse)

    def _tick_uptime(self):
        if not self._running or self._start_time is None:
            self._uptime_lbl.configure(text="")
            return
        delta = datetime.now() - self._start_time
        h, rem = divmod(int(delta.total_seconds()), 3600)
        m, s   = divmod(rem, 60)
        self._uptime_lbl.configure(text=f"⏱ {h:02d}:{m:02d}:{s:02d}")
        self.after(1000, self._tick_uptime)

    def _on_bot_stopped(self):
        was_intentional = getattr(self, '_intentional_stop', False)
        self._intentional_stop = False

        self._running    = False
        self._start_time = None
        self._stop_event = None
        self._bot_thread = None
        self._sb_broker_lbl.configure(text="⚫  Broker: —", text_color=C["muted"])
        self._sb_funds_lbl.configure(text="")
        self._set_card('broker', text="—", text_color=C["muted"])
        self._uptime_lbl.configure(text="")
        self._start_btn.configure(state="normal")
        self._stop_btn.configure(state="disabled")

        if was_intentional:
            self._status_dot.configure(text="⏹  BOT GESTOPPT", text_color=C["red"])
            self._log_append(f"[{datetime.now():%H:%M:%S}]  Bot gestoppt.\n")
        else:
            self._status_dot.configure(text="⚠️  BOT ABGESTÜRZT", text_color=C["amber"])
            self._log_append(
                f"[{datetime.now():%H:%M:%S}]  ⚠️  Bot unerwartet beendet — "
                f"automatischer Neustart in 30 Sekunden...\n")
            self._auto_restart_countdown(30)

    def _auto_restart_countdown(self, secs: int):
        if not hasattr(self, '_intentional_stop') or getattr(self, '_intentional_stop', False):
            return  # Benutzer hat manuell gestoppt — kein Neustart
        if self._running:
            return  # Wurde bereits neu gestartet
        if secs <= 0:
            self._log_append(f"[{datetime.now():%H:%M:%S}]  🔄  Automatischer Neustart...\n")
            self._start_bot()
            return
        self._status_dot.configure(
            text=f"🔄  NEUSTART in {secs}s", text_color=C["amber"])
        self.after(1000, lambda: self._auto_restart_countdown(secs - 1))

    # Log-Zeile analysieren und passende Farbe wählen
    _LOG_TAGS = [
        (["✅", "Bracket-Order", "Fill", "geschlossen", "TRADE"], "green"),
        (["❌", "FEHLER", "fehlgeschlagen", "KRITISCHER"], "red"),
        (["⚠️", "⚠", "BLOCKIERT", "Timeout", "übersprungen"], "amber"),
        (["🔔", "TRIGGER", "ZYKLUS", "═"], "cyan"),
        (["🚀", "Trade:", "Score"], "blue"),
        (["─", "Scan abgeschlossen", "Pause"], "dim"),
    ]

    def _log_append(self, text: str):
        self._log.configure(state="normal")
        tb = self._log._textbox
        start_idx = tb.index("end-1c")
        tag = None
        for keywords, t in self._LOG_TAGS:
            if any(kw in text for kw in keywords):
                tag = t
                break
        if tag:
            tb.insert("end", text, tag)
        else:
            tb.insert("end", text)

        # Log-Suche: neue Zeile gegen aktiven Filter prüfen (Puffer bleibt vollständig)
        q = self._log_search_query
        matches = (not q) or (q in text.lower())
        if q and not matches:
            tb.tag_add("hidden", start_idx, tb.index("end-1c"))
        elif q and matches:
            self._log_search_hits += 1
            self._log_search_count_lbl.configure(text=f"{self._log_search_hits} Treffer")

        if self._auto_scroll and matches:
            tb.see("end")
        self._log.configure(state="disabled")
        self._log_lines += text.count("\n")
        if self._log_lines > 0:
            self._log_count_lbl.configure(text=f"{self._log_lines} Zeilen")

    def _clear_log(self):
        self._log.configure(state="normal")
        self._log.delete("1.0", "end")
        self._log.configure(state="disabled")
        self._log_lines = 0
        self._log_search_hits = 0
        self._log_count_lbl.configure(text="")
        if self._log_search_query:
            self._log_search_count_lbl.configure(text="0 Treffer")

    def _apply_log_filter(self):
        """Filtert die komplette Log-Anzeige neu (wird beim Tippen aufgerufen)."""
        tb = self._log._textbox
        q = self._log_search_var.get().strip().lower()
        self._log_search_query = q
        self._log.configure(state="normal")
        tb.tag_remove("hidden", "1.0", "end")
        hits = 0
        if q:
            last_line = int(tb.index("end-1c").split(".")[0])
            for i in range(1, last_line + 1):
                line_text = tb.get(f"{i}.0", f"{i}.end").lower()
                if q in line_text:
                    hits += 1
                else:
                    tb.tag_add("hidden", f"{i}.0", f"{i + 1}.0")
        self._log.configure(state="disabled")
        self._log_search_hits = hits
        self._log_search_count_lbl.configure(text=f"{hits} Treffer" if q else "")
        if not q:
            tb.see("end")

    def _clear_log_search(self):
        self._log_search_var.set("")
        self._apply_log_filter()
        self._log._textbox.see("end")

    def _restart_app(self):
        """Startet die App neu — lädt dabei ggf. die neue launcher.py."""
        if self._running:
            self._stop_bot()

        if sys.platform == "win32":
            # Windows: laufende EXE kann nicht per subprocess neu gestartet werden.
            # Stattdessen: saubere Meldung, User startet manuell neu.
            self._update_bar_set(
                "  ✅  Update installiert — bitte App manuell neu starten", "#4ade80")
            try:
                import tkinter.messagebox as mb
                mb.showinfo(
                    "Update installiert",
                    "Das Update wurde erfolgreich installiert.\n\n"
                    "Bitte die App jetzt schließen und erneut starten.",
                    parent=self)
            except Exception:
                pass
            self.destroy()
        else:
            try:
                subprocess.Popen([sys.executable] + [a for a in sys.argv if a != '--bootstrap'])
            except Exception:
                pass
            self.destroy()

    # ══════════════════════════════════════════════════════════════════════════
    # BACKTEST TAB
    # ══════════════════════════════════════════════════════════════════════════

    def _build_backtest(self, parent):
        parent.configure(fg_color=C["surface"])

        hdr = ctk.CTkFrame(parent, fg_color=C["header"], corner_radius=0, height=52)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="🧪  Backtest — Szenario-Vergleich",
                     font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=C["accent"]).pack(side="left", padx=16)

        sc = ctk.CTkScrollableFrame(parent, fg_color=C["surface"])
        sc.pack(fill="both", expand=True)

        # ── Zeitraum ──────────────────────────────────────────────────────────
        zr = ctk.CTkFrame(sc, fg_color=C["surface2"], corner_radius=8)
        zr.pack(fill="x", padx=12, pady=(10, 0))
        ctk.CTkLabel(zr, text="Zeitraum:", font=ctk.CTkFont(size=12),
                     text_color=C["muted"]).pack(side="left", padx=(12, 6), pady=8)
        ctk.CTkLabel(zr, text="Von", text_color=C["text"],
                     font=ctk.CTkFont(size=12)).pack(side="left")
        self._bt_start = ctk.CTkEntry(zr, width=108,
                                      font=ctk.CTkFont(family="Courier", size=12),
                                      fg_color=C["bg"], border_color=C["border"],
                                      text_color=C["text"])
        self._bt_start.insert(0, "2024-10-01")
        self._bt_start.pack(side="left", padx=6)
        ctk.CTkLabel(zr, text="bis", text_color=C["text"],
                     font=ctk.CTkFont(size=12)).pack(side="left")
        self._bt_end = ctk.CTkEntry(zr, width=108,
                                    font=ctk.CTkFont(family="Courier", size=12),
                                    fg_color=C["bg"], border_color=C["border"],
                                    text_color=C["text"])
        self._bt_end.insert(0, datetime.now().strftime("%Y-%m-%d"))
        self._bt_end.pack(side="left", padx=6)

        # ── Parameter-Spalten ─────────────────────────────────────────────────
        BT_DEFS = [
            ("Take Profit %",    "take_profit",      "take_profit_pct",  0.70),
            ("DTE-Exit (Tage)",  "dte_exit",         "dte_exit",         0),
            ("Min IV (HV×1.3)", "min_vola",          "min_vola",         0.28),
            ("Min Credit $",     "min_credit_abs",   "min_credit_abs",   80),
            ("Stop Loss Mult",   "stop_loss_mult",   "stop_loss_mult",   2.0),
            ("Min Risk/Reward",  "min_risk_reward",  "min_risk_reward",  0.22),
            ("Min Score",        "entry_threshold",  "entry_threshold",  0.60),
        ]
        self._bt_vals_a = {
            bt_key: self.cfg.get(cfg_key, default)
            for _, bt_key, cfg_key, default in BT_DEFS
        }
        self._bt_fields_b: dict = {}

        po = ctk.CTkFrame(sc, fg_color="transparent")
        po.pack(fill="x", padx=12, pady=8)
        po.columnconfigure(0, weight=1)
        po.columnconfigure(1, weight=1)

        for ci, (title, badge) in enumerate([
            ("Szenario A", "Aus Einstellungen"),
            ("Szenario B", "Frei editierbar"),
        ]):
            col = ctk.CTkFrame(po, fg_color=C["surface2"], corner_radius=8)
            col.grid(row=0, column=ci, sticky="nsew",
                     padx=(0, 6) if ci == 0 else (6, 0))

            col_hf = ctk.CTkFrame(col, fg_color=C["border"], corner_radius=6, height=36)
            col_hf.pack(fill="x", padx=8, pady=(8, 4))
            col_hf.pack_propagate(False)
            ctk.CTkLabel(col_hf, text=title,
                         font=ctk.CTkFont(size=13, weight="bold"),
                         text_color=C["accent"]).pack(side="left", padx=10)
            ctk.CTkLabel(col_hf, text=badge,
                         font=ctk.CTkFont(size=10),
                         text_color=C["muted"]).pack(side="right", padx=10)

            for label, bt_key, cfg_key, default in BT_DEFS:
                rf = ctk.CTkFrame(col, fg_color="transparent")
                rf.pack(fill="x", padx=10, pady=2)
                ctk.CTkLabel(rf, text=label, anchor="w", width=130,
                             font=ctk.CTkFont(size=12),
                             text_color=C["text"]).pack(side="left")
                val = str(self.cfg.get(cfg_key, default))
                if ci == 0:
                    ctk.CTkLabel(rf, text=val, anchor="w", width=90,
                                 font=ctk.CTkFont(family="Courier", size=12),
                                 fg_color=C["bg"], corner_radius=4,
                                 text_color=C["muted"]).pack(side="left", padx=(6, 0),
                                                              ipady=3, ipadx=4)
                else:
                    e = ctk.CTkEntry(rf, width=90,
                                     font=ctk.CTkFont(family="Courier", size=12),
                                     fg_color=C["bg"], border_color=C["border"],
                                     text_color=C["text"])
                    e.insert(0, val)
                    e.pack(side="left", padx=(6, 0))
                    self._bt_fields_b[bt_key] = e

        # ── Kontroll-Zeile ────────────────────────────────────────────────────
        ctrl = ctk.CTkFrame(sc, fg_color="transparent")
        ctrl.pack(fill="x", padx=12, pady=(4, 0))

        self._bt_run_btn = ctk.CTkButton(
            ctrl, text="▶  Backtest starten", width=185, height=36,
            fg_color=C["accent"], hover_color="#009e78", text_color="#000000",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._bt_start_run)
        self._bt_run_btn.pack(side="left", padx=(0, 12))

        self._bt_status_lbl = ctk.CTkLabel(
            ctrl, text="Bereit — Parameter setzen und starten.",
            font=ctk.CTkFont(size=11), text_color=C["muted"])
        self._bt_status_lbl.pack(side="left")

        self._bt_export_btn = ctk.CTkButton(
            ctrl, text="⤓  PDF exportieren", width=160, height=36,
            fg_color=C["surface2"], hover_color=C["border"],
            text_color=C["muted"], font=ctk.CTkFont(size=12),
            state="disabled", command=self._bt_export_pdf)
        self._bt_export_btn.pack(side="right")

        # Ergebnis-Rahmen (wird nach Lauf eingeblendet)
        self._bt_result_frame = ctk.CTkFrame(sc, fg_color=C["surface2"], corner_radius=8)
        self._bt_results_data = None

        # Log
        ctk.CTkLabel(sc, text="  Log-Ausgabe", anchor="w",
                     font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=C["muted"]).pack(fill="x", padx=12, pady=(12, 2))
        self._bt_log = ctk.CTkTextbox(
            sc, height=200,
            font=ctk.CTkFont(family="Courier", size=10),
            fg_color=C["bg"], text_color=C["text"],
            border_color=C["border"], border_width=1)
        self._bt_log.pack(fill="x", padx=12, pady=(0, 16))
        self._bt_log.configure(state="disabled")

    def _bt_start_run(self):
        try:
            params_b = {k: float(e.get()) for k, e in self._bt_fields_b.items()}
        except ValueError as ve:
            self._bt_status_lbl.configure(
                text=f"❌ Ungültige Eingabe: {ve}", text_color=C["red"])
            return
        start = self._bt_start.get().strip()
        end   = self._bt_end.get().strip()
        if not (start and end):
            self._bt_status_lbl.configure(text="❌ Zeitraum fehlt", text_color=C["red"])
            return
        self._bt_run_btn.configure(state="disabled", text="⏳  Läuft...")
        self._bt_export_btn.configure(state="disabled")
        self._bt_result_frame.pack_forget()
        self._bt_log.configure(state="normal")
        self._bt_log.delete("1.0", "end")
        self._bt_log.configure(state="disabled")
        self._bt_status_lbl.configure(
            text="📥 Marktdaten laden (30–60s)...", text_color=C["muted"])
        threading.Thread(
            target=self._bt_run_thread,
            args=(dict(self._bt_vals_a), params_b, start, end),
            daemon=True
        ).start()

    def _bt_run_thread(self, params_a, params_b, start_date, end_date):
        import importlib.util, io
        from contextlib import redirect_stdout

        def upd(msg, col=C["muted"]):
            self.after(0, lambda m=msg, c=col:
                       self._bt_status_lbl.configure(text=m, text_color=c))
        try:
            bt_path = None
            for base in [_BASE, _BUNDLE_BASE]:
                p = os.path.join(base, "backtest.py")
                if os.path.exists(p):
                    bt_path = p
                    break
            if not bt_path:
                raise FileNotFoundError("backtest.py nicht gefunden")

            spec = importlib.util.spec_from_file_location("_bt_run", bt_path)
            bt   = importlib.util.module_from_spec(spec)
            with redirect_stdout(io.StringIO()):
                spec.loader.exec_module(bt)

            upd("📥 Marktdaten laden...")
            with redirect_stdout(io.StringIO()):
                sym_data = bt.load_data(start_date, end_date)

            from datetime import datetime as _dt
            start_dt = _dt.strptime(start_date, "%Y-%m-%d").date()
            end_dt   = _dt.strptime(end_date,   "%Y-%m-%d").date()
            all_ds = set()
            for d in sym_data.values():
                all_ds |= set(d.keys())
            all_dates = sorted(d for d in all_ds if start_dt <= d <= end_dt)

            results, log_parts = [], []
            for label, params in [("A", params_a), ("B", params_b)]:
                upd(f"🔁 Szenario {label} simuliert...")
                bt.MIN_VOLA        = float(params["min_vola"])
                bt.MIN_CREDIT_ABS  = float(params["min_credit_abs"])
                bt.STOP_LOSS_MULT  = float(params["stop_loss_mult"])
                bt.MIN_RISK_REWARD = float(params["min_risk_reward"])
                bt.ENTRY_THRESHOLD = float(params["entry_threshold"])
                tp     = float(params["take_profit"])
                dte_on = int(float(params["dte_exit"])) > 0
                trades, daily_pnl = BotLauncher._bt_run_scenario(
                    bt, sym_data, all_dates, start_dt, end_dt, tp, dte_on)
                m = BotLauncher._bt_compute_metrics(trades, daily_pnl)
                buf = io.StringIO()
                with redirect_stdout(buf):
                    bt.print_results(trades, daily_pnl, {}, start_date, end_date)
                log_parts.append(
                    f"{'═'*58}\n  SZENARIO {label}\n{'═'*58}\n{buf.getvalue()}")
                results.append({"label": label, "params": params, "m": m})

            full_log = "\n".join(log_parts)
            self.after(0, lambda r=results, lg=full_log:
                       self._bt_show_results(r, lg, start_date, end_date))
        except Exception:
            import traceback
            err = traceback.format_exc()
            self.after(0, lambda e=err: self._bt_on_error(e))

    @staticmethod
    def _bt_run_scenario(bt, sym_data, all_dates, start_dt, end_dt,
                         take_profit_pct, dte_exit_on):
        from collections import defaultdict
        from datetime import timedelta
        open_pos, sec_cnt, trades, daily_pnl = {}, defaultdict(int), [], {}
        for day in all_dates:
            day_pnl, to_close = 0.0, []
            for sym, pos in list(open_pos.items()):
                sig, de = pos["sig"], sym_data[sym].get(day)
                if de is None:
                    continue
                price    = de[0]
                dte_left = max(0, (pos["expiry_date"] - day).days)
                sv       = bt.spread_value(price, sig["short_strike"],
                                           sig["long_strike"], sig["iv"], dte_left)
                tp_thr = sig["credit_ps"] * (1 - take_profit_pct)
                sl_thr = sig["credit_ps"] * bt.STOP_LOSS_MULT
                if dte_left <= 0:
                    reason = "EXPIRY"
                elif sv <= tp_thr:
                    reason = "TAKE_PROFIT"
                elif sv >= sl_thr:
                    reason = "STOP_LOSS"
                elif (dte_exit_on and dte_left <= bt.DTE_EXIT
                      and (price - sig["short_strike"]) / price < bt.BUFFER_MIN_PCT):
                    reason = "DTE_EXIT"
                else:
                    reason = None
                if reason:
                    to_close.append((sym, pos, (sig["credit_ps"] - sv) * 100, reason))
            for sym, pos, pnl, reason in to_close:
                sec = bt.SECTOR_MAP.get(sym, "?")
                sec_cnt[sec] = max(0, sec_cnt[sec] - 1)
                del open_pos[sym]
                day_pnl += pnl
                trades.append({
                    "symbol": sym, "sector": sec,
                    "entry_date": pos["entry_date"].isoformat(),
                    "exit_date": day.isoformat(),
                    "dte_held": (day - pos["entry_date"]).days,
                    "credit": round(pos["sig"]["credit"], 2),
                    "pnl": round(pnl, 2), "exit_reason": reason,
                })
            daily_pnl[day] = round(day_pnl, 2)
            slots = bt.MAX_POSITIONS - len(open_pos)
            if slots <= 0:
                continue
            candidates = []
            for sym in bt.WATCHLIST:
                if sym in open_pos or sym not in sym_data:
                    continue
                de = sym_data[sym].get(day)
                if de is None:
                    continue
                price, iv = de
                sig = bt.evaluate_signal(price, iv)
                if sig is None:
                    continue
                sec = bt.SECTOR_MAP.get(sym, "?")
                if sec_cnt[sec] >= bt.MAX_PER_SECTOR:
                    continue
                candidates.append((sym, sig, sec))
            candidates.sort(key=lambda x: x[1]["score"], reverse=True)
            for sym, sig, sec in candidates:
                if len(open_pos) >= bt.MAX_POSITIONS or sym in open_pos:
                    break
                from datetime import timedelta as _td
                open_pos[sym] = {
                    "entry_date": day,
                    "expiry_date": day + _td(days=bt.FIXED_DTE),
                    "sig": sig,
                }
                sec_cnt[sec] += 1
        if all_dates:
            last = all_dates[-1]
            for sym, pos in list(open_pos.items()):
                sig = pos["sig"]
                de  = sym_data[sym].get(last)
                price    = de[0] if de else sig.get("entry_price", sig["short_strike"])
                dte_left = max(0, (pos["expiry_date"] - last).days)
                sv       = bt.spread_value(price, sig["short_strike"],
                                           sig["long_strike"], sig["iv"], dte_left)
                trades.append({
                    "symbol": sym, "sector": bt.SECTOR_MAP.get(sym, "?"),
                    "entry_date": pos["entry_date"].isoformat(),
                    "exit_date": last.isoformat(),
                    "dte_held": (last - pos["entry_date"]).days,
                    "credit": round(sig["credit"], 2),
                    "pnl": round((sig["credit_ps"] - sv) * 100, 2),
                    "exit_reason": "END_OF_BACKTEST",
                })
        return trades, daily_pnl

    @staticmethod
    def _bt_compute_metrics(trades, daily_pnl):
        from collections import defaultdict
        if not trades:
            return None
        wins   = [t for t in trades if t["pnl"] > 0]
        losses = [t for t in trades if t["pnl"] <= 0]
        n      = len(trades)
        total  = sum(t["pnl"] for t in trades)
        gw     = sum(t["pnl"] for t in wins)
        gl     = abs(sum(t["pnl"] for t in losses))
        pf     = gw / gl if gl > 0 else float("inf")
        cum, peak, max_dd = 0.0, 0.0, 0.0
        for d in sorted(daily_pnl):
            cum += daily_pnl[d]
            peak = max(peak, cum)
            max_dd = max(max_dd, peak - cum)
        exits = defaultdict(int)
        for t in trades:
            exits[t["exit_reason"]] += 1
        return {
            "n": n, "total": total,
            "wr": len(wins) / n,
            "pf": pf, "max_dd": max_dd,
            "wins": len(wins), "losses": len(losses),
            "avg_hold": sum(t["dte_held"] for t in trades) / n,
            "exits": dict(exits),
        }

    def _bt_show_results(self, results, log_text, start_date, end_date):
        for w in self._bt_result_frame.winfo_children():
            w.destroy()

        m_a, m_b = results[0]["m"], results[1]["m"]

        rfhdr = ctk.CTkFrame(self._bt_result_frame,
                             fg_color=C["border"], corner_radius=6, height=34)
        rfhdr.pack(fill="x", padx=8, pady=(8, 4))
        rfhdr.pack_propagate(False)
        ctk.CTkLabel(rfhdr, text="  Ergebnisse",
                     font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=C["accent"]).pack(side="left", padx=4)
        ctk.CTkLabel(rfhdr, text=f"{start_date} – {end_date}",
                     font=ctk.CTkFont(size=11), text_color=C["muted"]).pack(side="right", padx=12)

        table = ctk.CTkFrame(self._bt_result_frame, fg_color="transparent")
        table.pack(fill="x", padx=8, pady=(0, 8))

        hrow = ctk.CTkFrame(table, fg_color=C["border"], corner_radius=4)
        hrow.pack(fill="x", pady=(0, 2))
        for text, w, anch in [("Kennzahl", 160, "w"), ("Szenario A", 130, "e"),
                               ("Szenario B", 130, "e"), ("Gewinner", 80, "w")]:
            ctk.CTkLabel(hrow, text=text, width=w, anchor=anch,
                         font=ctk.CTkFont(size=11, weight="bold"),
                         text_color=C["muted"]).pack(side="left", padx=6, pady=5)

        ROWS = [
            ("Gesamt P&L",    lambda m: f"${m['total']:+,.0f}", "max", "total"),
            ("Win-Rate",      lambda m: f"{m['wr']:.1%}",       "max", "wr"),
            ("Trades",        lambda m: str(m['n']),             None,  None),
            ("Profit-Faktor", lambda m: f"{m['pf']:.2f}×",      "max", "pf"),
            ("Max Drawdown",  lambda m: f"${m['max_dd']:,.0f}",  "min", "max_dd"),
            ("Ø Haltedauer",  lambda m: f"{m['avg_hold']:.0f}d", None,  None),
        ]
        for ri, (label, fmt, compare, key) in enumerate(ROWS):
            va = fmt(m_a) if m_a else "—"
            vb = fmt(m_b) if m_b else "—"
            ca, cb, winner = C["text"], C["text"], ""
            if m_a and m_b and compare and key:
                ra, rb = m_a.get(key, 0), m_b.get(key, 0)
                if compare == "max":
                    if ra > rb:
                        ca, winner, cb = C["green"], "A  ✓", C["muted"]
                    elif rb > ra:
                        cb, winner, ca = C["green"], "B  ✓", C["muted"]
                else:
                    if ra < rb:
                        ca, winner, cb = C["green"], "A  ✓", C["muted"]
                    elif rb < ra:
                        cb, winner, ca = C["green"], "B  ✓", C["muted"]
            bg = C["surface2"] if ri % 2 == 0 else "transparent"
            drow = ctk.CTkFrame(table, fg_color=bg, corner_radius=4)
            drow.pack(fill="x", pady=1)
            ctk.CTkLabel(drow, text=label, width=160, anchor="w",
                         font=ctk.CTkFont(size=12), text_color=C["text"]).pack(
                         side="left", padx=6, pady=4)
            ctk.CTkLabel(drow, text=va, width=130, anchor="e",
                         font=ctk.CTkFont(family="Courier", size=12, weight="bold"),
                         text_color=ca).pack(side="left", padx=6)
            ctk.CTkLabel(drow, text=vb, width=130, anchor="e",
                         font=ctk.CTkFont(family="Courier", size=12, weight="bold"),
                         text_color=cb).pack(side="left", padx=6)
            ctk.CTkLabel(drow, text=winner, width=80, anchor="w",
                         font=ctk.CTkFont(size=11),
                         text_color=C["green"] if winner else C["muted"]).pack(
                         side="left", padx=6)

        self._bt_result_frame.pack(fill="x", padx=12, pady=(8, 0))
        self._bt_run_btn.configure(state="normal", text="▶  Backtest starten")
        self._bt_export_btn.configure(state="normal", text_color=C["text"])
        self._bt_status_lbl.configure(text="✅ Fertig!", text_color=C["green"])
        self._bt_log.configure(state="normal")
        self._bt_log.delete("1.0", "end")
        self._bt_log.insert("1.0", log_text)
        self._bt_log.configure(state="disabled")
        self._bt_results_data = (results, log_text, start_date, end_date)

    def _bt_on_error(self, err):
        self._bt_run_btn.configure(state="normal", text="▶  Backtest starten")
        self._bt_status_lbl.configure(text="❌ Fehler — siehe Log", text_color=C["red"])
        self._bt_log.configure(state="normal")
        self._bt_log.insert("end", f"\n❌ FEHLER:\n{err}")
        self._bt_log.configure(state="disabled")

    def _bt_export_pdf(self):
        if not self._bt_results_data:
            return
        results, log_text, start_date, end_date = self._bt_results_data
        try:
            from fpdf import FPDF
        except ImportError:
            self._bt_status_lbl.configure(
                text="fpdf2 wird installiert...", text_color=C["amber"])
            self.update_idletasks()
            try:
                import subprocess as _pip
                _pip.run([sys.executable, "-m", "pip", "install", "fpdf2"],
                         check=True, capture_output=True)
                from fpdf import FPDF
                self._bt_status_lbl.configure(text="fpdf2 installiert ✓", text_color=C["green"])
            except Exception as _ie:
                self._bt_status_lbl.configure(
                    text=f"fpdf2 Install fehlgeschlagen: {_ie}", text_color=C["red"])
                return
        import tempfile, subprocess as _sp

        m_a, m_b = results[0]["m"], results[1]["m"]
        p_a, p_b = results[0]["params"], results[1]["params"]

        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.set_margins(15, 20, 15)
        pdf.add_page()
        W = 180

        # Titel
        pdf.set_font("Helvetica", "B", 20)
        pdf.set_text_color(0, 160, 120)
        pdf.multi_cell(W, 12, "Backtest Report", align="L")
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(100, 120, 140)
        pdf.multi_cell(W, 6, f"Zeitraum: {start_date}  bis  {end_date}", align="L")
        pdf.multi_cell(W, 6, f"Erstellt: {datetime.now().strftime('%d.%m.%Y %H:%M')}", align="L")
        pdf.ln(4)
        pdf.set_draw_color(0, 160, 120)
        pdf.line(15, pdf.get_y(), 195, pdf.get_y())
        pdf.ln(8)

        # Parameter-Tabelle
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(0, 160, 120)
        pdf.multi_cell(W, 8, "Parameter", align="L")
        pdf.ln(2)
        pdf.set_fill_color(26, 47, 80)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 9)
        for txt, w in [("Parameter", 80), ("Szenario A", 50), ("Szenario B", 50)]:
            pdf.cell(w, 7, txt, border=1, fill=True, align="C")
        pdf.ln()
        param_keys = [
            ("Take Profit %",   "take_profit"),
            ("DTE-Exit (Tage)", "dte_exit"),
            ("Min IV",          "min_vola"),
            ("Min Credit $",    "min_credit_abs"),
            ("Stop Loss Mult",  "stop_loss_mult"),
            ("Min Risk/Reward", "min_risk_reward"),
            ("Min Score",       "entry_threshold"),
        ]
        for i, (label, key) in enumerate(param_keys):
            r, g, b = (243, 248, 255) if i % 2 == 0 else (255, 255, 255)
            pdf.set_fill_color(r, g, b)
            pdf.set_text_color(30, 41, 59)
            pdf.set_font("Helvetica", "", 9)
            pdf.cell(80, 6, label, border=1, fill=True, align="L")
            pdf.cell(50, 6, str(p_a.get(key, "")), border=1, fill=True, align="C")
            pdf.cell(50, 6, str(p_b.get(key, "")), border=1, fill=True, align="C")
            pdf.ln()
        pdf.ln(8)

        # Ergebnis-Tabelle
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(0, 160, 120)
        pdf.multi_cell(W, 8, "Ergebnisse", align="L")
        pdf.ln(2)
        pdf.set_fill_color(26, 47, 80)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 9)
        for txt, w in [("Kennzahl", 70), ("Szenario A", 40), ("Szenario B", 40), ("Gewinner", 30)]:
            pdf.cell(w, 7, txt, border=1, fill=True, align="C")
        pdf.ln()
        ROWS = [
            ("Gesamt P&L",    lambda m: f"${m['total']:+,.0f}", "max", "total"),
            ("Win-Rate",      lambda m: f"{m['wr']:.1%}",       "max", "wr"),
            ("Trades",        lambda m: str(m['n']),             None,  None),
            ("Profit-Faktor", lambda m: f"{m['pf']:.2f}x",      "max", "pf"),
            ("Max Drawdown",  lambda m: f"${m['max_dd']:,.0f}",  "min", "max_dd"),
            ("Haltedauer",    lambda m: f"{m['avg_hold']:.0f}d", None,  None),
        ]
        for i, (label, fmt, compare, key) in enumerate(ROWS):
            va = fmt(m_a) if m_a else "-"
            vb = fmt(m_b) if m_b else "-"
            winner = ""
            ca = cb = (30, 41, 59)
            cw = (160, 160, 160)
            if m_a and m_b and compare and key:
                ra, rb = m_a.get(key, 0), m_b.get(key, 0)
                if compare == "max":
                    if ra > rb:   winner, ca, cw = "A", (22, 163, 74), (22, 163, 74)
                    elif rb > ra: winner, cb, cw = "B", (22, 163, 74), (22, 163, 74)
                else:
                    if ra < rb:   winner, ca, cw = "A", (22, 163, 74), (22, 163, 74)
                    elif rb < ra: winner, cb, cw = "B", (22, 163, 74), (22, 163, 74)
            r, g, b = (243, 248, 255) if i % 2 == 0 else (255, 255, 255)
            pdf.set_fill_color(r, g, b)
            pdf.set_font("Helvetica", "", 9)
            pdf.set_text_color(30, 41, 59)
            pdf.cell(70, 6, label, border=1, fill=True, align="L")
            pdf.set_text_color(*ca)
            pdf.set_font("Helvetica", "B" if winner == "A" else "", 9)
            pdf.cell(40, 6, va, border=1, fill=True, align="C")
            pdf.set_text_color(*cb)
            pdf.set_font("Helvetica", "B" if winner == "B" else "", 9)
            pdf.cell(40, 6, vb, border=1, fill=True, align="C")
            pdf.set_text_color(*cw)
            pdf.set_font("Helvetica", "B" if winner else "", 9)
            pdf.cell(30, 6, winner, border=1, fill=True, align="C")
            pdf.ln()
        pdf.ln(8)

        # Log
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(0, 160, 120)
        pdf.multi_cell(W, 8, "Log-Ausgabe", align="L")
        pdf.ln(2)
        pdf.set_draw_color(0, 160, 120)
        pdf.line(15, pdf.get_y(), 195, pdf.get_y())
        pdf.ln(4)
        pdf.set_font("Courier", "", 7)
        pdf.set_text_color(60, 80, 100)
        pdf.multi_cell(W, 3.8, BotLauncher._sanitize_for_pdf(log_text))

        path = tempfile.mktemp(suffix=".pdf")
        pdf.output(path)
        if sys.platform == "darwin":
            _sp.Popen(["open", path])
        elif sys.platform == "win32":
            os.startfile(path)
        else:
            _sp.Popen(["xdg-open", path])

    @staticmethod
    def _sanitize_for_pdf(text: str) -> str:
        ch = {
            '═': '=', '─': '-', '│': '|', '└': '+', '┌': '+',
            '┐': '+', '┘': '+', '├': '+', '┤': '+', '┬': '+',
            '┴': '+', '┼': '+', '→': '->', '←': '<-',
            '✓': 'OK', '✗': 'X', '⚠': '(!)', '✅': '[OK]',
            '❌': '[ERR]', '⏳': '...', '🔁': '[->]', '📥': '[DL]',
            '📄': '[DOC]', '🔬': '[BT]', '▶': '>', '◀': '<',
            '≥': '>=', '≤': '<=',
        }
        for old, new in ch.items():
            text = text.replace(old, new)
        return text.encode('latin-1', errors='replace').decode('latin-1')

    # ══════════════════════════════════════════════════════════════════════════
    # ANALYSE TAB
    # ══════════════════════════════════════════════════════════════════════════

    def _build_analyse(self, parent):
        parent.configure(fg_color=C["surface"])

        hdr = ctk.CTkFrame(parent, fg_color=C["header"], corner_radius=0, height=52)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="📈  Shadow Trade Analyse",
                     font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=C["accent"]).pack(side="left", padx=16)

        sc = ctk.CTkScrollableFrame(parent, fg_color=C["surface"])
        sc.pack(fill="both", expand=True)

        # Datei-Info
        shadow_path = os.path.join(_BASE, "shadow_trades.jsonl")
        fi = ctk.CTkFrame(sc, fg_color=C["surface2"], corner_radius=8)
        fi.pack(fill="x", padx=12, pady=(10, 0))
        ctk.CTkLabel(fi, text="Datei:", font=ctk.CTkFont(size=12),
                     text_color=C["muted"]).pack(side="left", padx=(12, 6), pady=8)
        ctk.CTkLabel(fi, text=shadow_path,
                     font=ctk.CTkFont(family="Courier", size=11),
                     text_color=C["text"]).pack(side="left")
        self._an_count_lbl = ctk.CTkLabel(fi, text="",
                                          font=ctk.CTkFont(size=11),
                                          text_color=C["muted"])
        self._an_count_lbl.pack(side="right", padx=12)
        try:
            with open(shadow_path) as _f:
                self._an_count_lbl.configure(text=f"{sum(1 for _ in _f)} Einträge")
        except Exception:
            pass

        # Kontroll-Leiste
        ctrl = ctk.CTkFrame(sc, fg_color="transparent")
        ctrl.pack(fill="x", padx=12, pady=(8, 0))

        self._an_run_btn = ctk.CTkButton(
            ctrl, text="▶  Analyse starten", width=170, height=36,
            fg_color=C["accent"], hover_color="#009e78", text_color="#000000",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._an_start_run)
        self._an_run_btn.pack(side="left", padx=(0, 12))

        self._an_status_lbl = ctk.CTkLabel(
            ctrl, text="Bereit — Klick zum Start.",
            font=ctk.CTkFont(size=11), text_color=C["muted"])
        self._an_status_lbl.pack(side="left")

        self._an_export_btn = ctk.CTkButton(
            ctrl, text="⤓  PDF exportieren", width=160, height=36,
            fg_color=C["surface2"], hover_color=C["border"],
            text_color=C["muted"], font=ctk.CTkFont(size=12),
            state="disabled", command=self._an_export_pdf)
        self._an_export_btn.pack(side="right")

        # Output
        ctk.CTkLabel(sc, text="  Analyse-Ausgabe", anchor="w",
                     font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=C["muted"]).pack(fill="x", padx=12, pady=(12, 2))
        self._an_output = ctk.CTkTextbox(
            sc, height=520,
            font=ctk.CTkFont(family="Courier", size=10),
            fg_color=C["bg"], text_color=C["text"],
            border_color=C["border"], border_width=1)
        self._an_output.pack(fill="both", expand=True, padx=12, pady=(0, 16))
        self._an_output.configure(state="disabled")
        self._an_output_text = None

        # ── Gate-Funnel Sektion ───────────────────────────────────────────────
        ctk.CTkLabel(sc, text="  🔻 Gate-Funnel Auswertung", anchor="w",
                     font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=C["accent"]).pack(fill="x", padx=12, pady=(18, 2))

        funnel_fi = ctk.CTkFrame(sc, fg_color=C["surface2"], corner_radius=8)
        funnel_fi.pack(fill="x", padx=12)
        ctk.CTkLabel(funnel_fi, text="Datei:", font=ctk.CTkFont(size=12),
                     text_color=C["muted"]).pack(side="left", padx=(12, 6), pady=8)
        _fpath = os.path.join(_BASE, "funnel_log.jsonl")
        ctk.CTkLabel(funnel_fi, text=_fpath,
                     font=ctk.CTkFont(family="Courier", size=11),
                     text_color=C["text"]).pack(side="left")
        self._funnel_count_lbl = ctk.CTkLabel(funnel_fi, text="",
                                              font=ctk.CTkFont(size=11),
                                              text_color=C["muted"])
        self._funnel_count_lbl.pack(side="right", padx=12)
        try:
            with open(_fpath) as _ff:
                self._funnel_count_lbl.configure(text=f"{sum(1 for _ in _ff)} Scans")
        except Exception:
            self._funnel_count_lbl.configure(text="(noch keine Daten)")

        funnel_ctrl = ctk.CTkFrame(sc, fg_color="transparent")
        funnel_ctrl.pack(fill="x", padx=12, pady=(8, 0))
        self._funnel_btn = ctk.CTkButton(
            funnel_ctrl, text="▶  Funnel auswerten", width=170, height=36,
            fg_color=C["accent"], hover_color="#009e78", text_color="#000000",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._funnel_run)
        self._funnel_btn.pack(side="left", padx=(0, 12))
        self._funnel_status_lbl = ctk.CTkLabel(
            funnel_ctrl, text="Bereit — Klick zum Start.",
            font=ctk.CTkFont(size=11), text_color=C["muted"])
        self._funnel_status_lbl.pack(side="left")

        ctk.CTkLabel(sc, text="  Funnel-Ausgabe", anchor="w",
                     font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=C["muted"]).pack(fill="x", padx=12, pady=(12, 2))
        self._funnel_output = ctk.CTkTextbox(
            sc, height=280,
            font=ctk.CTkFont(family="Courier", size=10),
            fg_color=C["bg"], text_color=C["text"],
            border_color=C["border"], border_width=1)
        self._funnel_output.pack(fill="both", expand=True, padx=12, pady=(0, 16))
        self._funnel_output.configure(state="disabled")

    def _funnel_run(self):
        self._funnel_btn.configure(state="disabled", text="⏳  Läuft...")
        self._funnel_status_lbl.configure(text="Auswertung läuft...", text_color=C["muted"])
        threading.Thread(target=self._funnel_run_thread, daemon=True).start()

    def _funnel_run_thread(self):
        try:
            import json as _j, collections
            fpath = os.path.join(_BASE, "funnel_log.jsonl")
            if not os.path.exists(fpath):
                self.after(0, lambda: self._funnel_show("Keine Daten — funnel_log.jsonl nicht gefunden.\nBot muss mindestens einen Scan-Zyklus gelaufen sein."))
                return
            lines = []
            with open(fpath, encoding="utf-8") as _ff:
                for _l in _ff:
                    _l = _l.strip()
                    if _l:
                        try: lines.append(_j.loads(_l))
                        except Exception: pass
            if not lines:
                self.after(0, lambda: self._funnel_show("Keine auswertbaren Einträge."))
                return

            total_scans   = len(lines)
            total_qual    = sum(l.get("qualified", 0) for l in lines)
            gate_totals   = collections.Counter()
            for l in lines:
                for g, n in l.get("gates", {}).items():
                    gate_totals[g] += n

            _LABELS = {
                "keine_daten":    "Keine Preisdaten",
                "kein_iv":        "Kein IV",
                "iv_floor":       "IV ≤ Floor / Rank",
                "earnings_hard":  "Earnings-HardBlock",
                "keine_strikes":  "Keine IB Strike-Map",
                "dte":            "Kein DTE im Fenster",
                "kein_otm_strike":"Kein OTM-Strike",
                "nicht_verbunden":"IB nicht verbunden",
                "kein_short":     "Short-Put nicht qualifizierbar",
                "kein_bid_ask":   "Kein Bid/Ask von IB",
                "liquidity":      "Bid/Ask-Spread zu weit",
                "kein_live_bid":  "Kein Live-Bid",
                "kein_live_data": "Keine Live-Daten",
                "prob_otm":       "P(Win) außerhalb Korridor",
                "prob_max_loss":  "P(MaxVerlust) zu hoch",
                "ev_ratio":       "EV-Ratio zu niedrig",
                "bs_schatzung":   "BS-Schätzung (kein echtes Bid)",
                "credit_hard":    "Credit < Minimum (Hard-Gate)",
                "score":          "Score < Schwelle (kein TRADE)",
            }
            first = lines[0].get("ts", "?")
            last  = lines[-1].get("ts", "?")
            avg_q = total_qual / total_scans if total_scans else 0

            out = []
            out.append("🔻 GATE-FUNNEL AUSWERTUNG")
            out.append("─" * 64)
            out.append(f"Zeitraum :  {first}  →  {last}")
            out.append(f"Scans    :  {total_scans}")
            out.append(f"Signale  :  {total_qual} qualifiziert  (Ø {avg_q:.2f} / Scan)")
            out.append("")
            out.append(f"  {'Gate':<40} {'Gesamt':>7}  {'Ø/Scan':>7}  Balken")
            out.append("  " + "─" * 60)
            for gate, total in gate_totals.most_common():
                label = _LABELS.get(gate, gate)
                avg   = total / total_scans
                bar   = "█" * min(20, round(avg * 2))
                out.append(f"  {label:<40} {total:>7}  {avg:>7.1f}  {bar}")
            self.after(0, lambda o="\n".join(out): self._funnel_show(o))
        except Exception:
            import traceback
            self.after(0, lambda e=traceback.format_exc(): self._funnel_show(f"❌ Fehler:\n{e}"))

    def _funnel_show(self, text):
        self._funnel_output.configure(state="normal")
        self._funnel_output.delete("1.0", "end")
        self._funnel_output.insert("1.0", text)
        self._funnel_output.configure(state="disabled")
        self._funnel_btn.configure(state="normal", text="▶  Funnel auswerten")
        self._funnel_status_lbl.configure(text="✅ Fertig!", text_color=C["green"])

    def _an_start_run(self):
        self._an_run_btn.configure(state="disabled", text="⏳  Läuft...")
        self._an_export_btn.configure(state="disabled")
        self._an_status_lbl.configure(text="Analyse läuft...", text_color=C["muted"])
        self._an_output.configure(state="normal")
        self._an_output.delete("1.0", "end")
        self._an_output.configure(state="disabled")
        threading.Thread(target=self._an_run_thread, daemon=True).start()

    def _an_run_thread(self):
        try:
            an_path = None
            for base in [_BASE, _BUNDLE_BASE]:
                p = os.path.join(base, "shadow_analyze.py")
                if os.path.exists(p):
                    an_path = p
                    break
            if not an_path:
                raise FileNotFoundError("shadow_analyze.py nicht gefunden")
            import io, importlib.util
            from contextlib import redirect_stdout
            buf = io.StringIO()
            old_argv = sys.argv[:]
            sys.argv = [an_path]
            try:
                with redirect_stdout(buf):
                    spec = importlib.util.spec_from_file_location("shadow_analyze", an_path)
                    mod  = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
            except SystemExit:
                pass
            finally:
                sys.argv = old_argv
            out = buf.getvalue() or "(keine Ausgabe)"
            self.after(0, lambda o=out: self._an_show_output(o))
        except Exception:
            import traceback
            self.after(0, lambda e=traceback.format_exc(): self._an_on_error(e))

    def _an_show_output(self, text):
        self._an_output.configure(state="normal")
        self._an_output.delete("1.0", "end")
        self._an_output.insert("1.0", text)
        self._an_output.configure(state="disabled")
        self._an_output_text = text
        self._an_run_btn.configure(state="normal", text="▶  Analyse starten")
        self._an_export_btn.configure(state="normal", text_color=C["text"])
        self._an_status_lbl.configure(text="✅ Fertig!", text_color=C["green"])

    def _an_on_error(self, err):
        self._an_output.configure(state="normal")
        self._an_output.insert("end", f"\n❌ FEHLER:\n{err}")
        self._an_output.configure(state="disabled")
        self._an_run_btn.configure(state="normal", text="▶  Analyse starten")
        self._an_status_lbl.configure(text="❌ Fehler aufgetreten", text_color=C["red"])

    def _an_export_pdf(self):
        if not self._an_output_text:
            return
        try:
            from fpdf import FPDF
        except ImportError:
            self._an_status_lbl.configure(
                text="fpdf2 wird installiert...", text_color=C["amber"])
            self.update_idletasks()
            try:
                import subprocess as _pip
                _pip.run([sys.executable, "-m", "pip", "install", "fpdf2"],
                         check=True, capture_output=True)
                from fpdf import FPDF
                self._an_status_lbl.configure(text="fpdf2 installiert ✓", text_color=C["green"])
            except Exception as _ie:
                self._an_status_lbl.configure(
                    text=f"fpdf2 Install fehlgeschlagen: {_ie}", text_color=C["red"])
                return
        import tempfile, subprocess as _sp

        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.set_margins(15, 20, 15)
        pdf.add_page()
        W = 180

        # Titel
        pdf.set_font("Helvetica", "B", 20)
        pdf.set_text_color(0, 160, 120)
        pdf.multi_cell(W, 12, "Shadow Trade Analyse", align="L")
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(100, 120, 140)
        pdf.multi_cell(W, 6, f"Erstellt: {datetime.now().strftime('%d.%m.%Y %H:%M')}", align="L")
        pdf.ln(4)
        pdf.set_draw_color(0, 160, 120)
        pdf.line(15, pdf.get_y(), 195, pdf.get_y())
        pdf.ln(8)

        # Analyse-Ausgabe
        pdf.set_font("Courier", "", 7.5)
        pdf.set_text_color(30, 41, 59)
        pdf.multi_cell(W, 4, BotLauncher._sanitize_for_pdf(self._an_output_text))

        path = tempfile.mktemp(suffix=".pdf")
        pdf.output(path)
        if sys.platform == "darwin":
            _sp.Popen(["open", path])
        elif sys.platform == "win32":
            os.startfile(path)
        else:
            _sp.Popen(["xdg-open", path])

    def on_closing(self):
        if self._running:
            dlg = ctk.CTkToplevel(self)
            dlg.title("Bot aktiv")
            dlg.geometry("380x140")
            dlg.resizable(False, False)
            dlg.configure(fg_color=C["surface"])
            dlg.grab_set()
            dlg.lift()
            ctk.CTkLabel(
                dlg,
                text="⚠️  Der Bot läuft noch.\nWirklich beenden?",
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color=C["amber"],
            ).pack(pady=(24, 12))
            btn_frame = ctk.CTkFrame(dlg, fg_color="transparent")
            btn_frame.pack()
            def _confirm():
                dlg.destroy()
                self._stop_bot()
                if self._bot_thread and self._bot_thread.is_alive():
                    self._bot_thread.join(timeout=5)
                self.destroy()
            ctk.CTkButton(btn_frame, text="Ja, beenden", width=140, height=34,
                          fg_color="#dc2626", hover_color="#b91c1c",
                          command=_confirm).pack(side="left", padx=8)
            ctk.CTkButton(btn_frame, text="Abbrechen", width=140, height=34,
                          fg_color=C["surface2"], hover_color=C["header"],
                          command=dlg.destroy).pack(side="left", padx=8)
        else:
            self.destroy()


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "com.bullputspreadbot.launcher")
        except Exception:
            pass

    # Aktiviere pending launcher-Update (launcher.py.new → launcher.py)
    _new = os.path.join(_BASE, "launcher.py.new")
    if os.path.exists(_new):
        try:
            shutil.move(_new, __file__)
        except Exception:
            pass  # Wenn es fehlschlägt: altes launcher.py bleibt erhalten

    app = BotLauncher()
    app.protocol("WM_DELETE_WINDOW", app.on_closing)
    app.mainloop()
