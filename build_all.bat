@echo off
chcp 65001 >nul
title file_sharer 构建流水线
color 0B

echo [1/3] 正在清理旧的构建残留...
rd /s /q dist build 2>nul
del /f /q "file_sharer.spec" 2>nul

echo.
echo [2/3] 正在使用 PyInstaller 编译...

:: 从 main.py 提取版本号（仅供 Inno 使用，此处取固定值也可）
for /f "tokens=3 delims= " %%v in ('findstr /C:"APP_VERSION" main.py') do (
    set RAW_VER=%%v
)
:: 去掉引号
set APP_VERSION=%RAW_VER:"=%

echo     检测到版本号: %APP_VERSION%

pyinstaller -F -w ^
  -n "file_sharer" ^
  -i icon.ico ^
  --add-data "icon.ico;." ^
  --add-data "templates;templates" ^
  --hidden-import=ttkbootstrap ^
  --hidden-import=pystray ^
  --hidden-import=PIL ^
  --hidden-import=PIL._imagingtk ^
  --hidden-import=pyperclip ^
  --hidden-import=flask ^
  --hidden-import=werkzeug ^
  --hidden-import=werkzeug.serving ^
  --hidden-import=werkzeug.middleware.proxy_fix ^
  --hidden-import=_cffi_backend ^
  main.py

if not exist "dist\file_sharer.exe" (
    echo.
    echo [X 错误] PyInstaller 编译失败，请检查上方报错。
    pause & exit /b 1
)

echo.
echo [3/3] 正在调用 Inno Setup 生成安装包...
set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"

if not exist "%ISCC%" (
    echo [!] 找不到 Inno Setup，已在 dist\ 生成免安装版 EXE。
    pause & exit /b 0
)

"%ISCC%" /DAppVersion="%APP_VERSION%" "setup.iss"

echo.
if %errorlevel% equ 0 (
    echo OK  安装包已生成在 Output\ 文件夹。
    start "" "Output"
) else (
    echo [X 错误] Inno Setup 打包失败。
)
pause