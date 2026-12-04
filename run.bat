@echo off
rem Double-click: split games and cut clips for every new video in A:\gameplay, then move each to A:\gameplay\used gameplay
cd /d "%~dp0"
python shorts.py run
pause
