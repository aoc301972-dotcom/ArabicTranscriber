; Inno Setup script - ملف تثبيت برنامج مُفرِّغ
[Setup]
AppName=مفرغ - تفريغ المحاورات العربية
AppVersion=1.0.0
AppPublisher=ArabicTranscriber
DefaultDirName={autopf}\ArabicTranscriber
DefaultGroupName=مفرغ
OutputDir=Output
OutputBaseFilename=ArabicTranscriber_Setup
SetupIconFile=icon.ico
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Languages]
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\ArabicTranscriber\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\مفرغ - تفريغ المحاورات العربية"; Filename: "{app}\ArabicTranscriber.exe"
Name: "{autodesktop}\مفرغ"; Filename: "{app}\ArabicTranscriber.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ArabicTranscriber.exe"; Description: "{cm:LaunchProgram,مفرغ}"; Flags: nowait postinstall skipifsilent
