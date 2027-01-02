; 表情转换 安装程序脚本（Inno Setup 6）
#define MyAppName "表情转换"
#define MyAppVersion "1.9.0"
#define MyAppExeName "表情转换.exe"

[Setup]
AppId={{7E4C2B6A-2F1D-4C8E-9A6B-3D5F1E7A2C90}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=表情转换
DefaultDirName={localappdata}\Programs\表情转换
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=release
OutputBaseFilename=表情转换-Setup-{#MyAppVersion}
SetupIconFile=app_icon.ico
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
VersionInfoVersion=1.9.0.0
VersionInfoDescription=表情转换 安装程序
VersionInfoProductName=表情转换
VersionInfoCompany=表情转换

[Languages]
Name: "chinese"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: checkedonce

[Files]
Source: "表情转换.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 表情转换"; Flags: nowait postinstall skipifsilent
