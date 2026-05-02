echo "Starting PyInstaller Build..."
python -m PyInstaller --noconfirm --onedir --windowed --icon "icon.ico" --add-data "templates;templates" --add-data "ico.png;." --add-data "icon.ico;." --name "FileSharer" main.py

if ($LASTEXITCODE -ne 0) {
    echo "PyInstaller Failed"
    exit $LASTEXITCODE
}

echo "Building Inno Setup Installer..."
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" setup.iss

if ($LASTEXITCODE -ne 0) {
    echo "ISCC Failed!"
    exit $LASTEXITCODE
}

echo "Completed. Installer is in Output directory."
