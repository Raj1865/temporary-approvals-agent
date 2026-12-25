@echo off
rem Start the app. Installs the packages on the first run.
cd /d "%~dp0"
set "READY=import sys; from importlib.util import find_spec; sys.exit(not all(map(find_spec, ('streamlit', 'langgraph', 'langchain_qdrant', 'openpyxl'))))"
".venv\Scripts\python.exe" -c "%READY%" >nul 2>nul && goto start

echo.
echo   The first start needs some free Python packages, about 120 MB.
echo   They go into the folder ".venv" next to this file.
echo   To download them now, press any key. If you do not want that, close this window.
echo.
pause >nul
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul || goto nopython
python -m venv --clear .venv || goto problem
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto problem

:start
".venv\Scripts\python.exe" -m streamlit run app.py
pause
exit /b

:nopython
echo   This needs Python 3.11 or newer. Get it from https://www.python.org and start this file again.
pause
exit /b 1

:problem
echo.
echo   That did not work. Check the internet connection and start this file again.
pause
exit /b 1
