[Setup]
AppName=File Sharer (内网文件分享)
AppVersion=1.1.0
AppPublisher=Antigravity
DefaultDirName={autopf}\FileSharer
DefaultGroupName=File Sharer
; 设置此句可让安装包开启后主动弹窗要求：“选择安装至当前用户还是全部用户(需要管理员)”
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=.\Output
OutputBaseFilename=FileSharer_Installer
SetupIconFile=icon.ico
Compression=lzma2/ultra64
SolidCompression=yes
UninstallDisplayIcon={app}\FileSharer.exe

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\FileSharer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\File Sharer"; Filename: "{app}\FileSharer.exe"; IconFilename: "{app}\icon.ico"
Name: "{autodesktop}\File Sharer"; Filename: "{app}\FileSharer.exe"; IconFilename: "{app}\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\FileSharer.exe"; Description: "{cm:LaunchProgram,File Sharer}"; Flags: nowait postinstall skipifsilent