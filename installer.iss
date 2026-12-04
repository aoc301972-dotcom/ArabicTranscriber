; Inno Setup script - ملف تثبيت برنامج مُفرِّغ
[Setup]
AppName=مفرغ - تفريغ المحاورات العربية
AppVersion=2.0.0
CloseApplications=force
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

Source: "fonts\NotoNaskhArabic.ttf"; DestDir: "{autofonts}"; FontInstall: "Noto Naskh Arabic"; Flags: onlyifdoesntexist uninsneveruninstall skipifsourcedoesntexist

[Icons]
Name: "{group}\مفرغ - تفريغ المحاورات العربية"; Filename: "{app}\ArabicTranscriber.exe"
Name: "{autodesktop}\مفرغ"; Filename: "{app}\ArabicTranscriber.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ArabicTranscriber.exe"; Description: "{cm:LaunchProgram,مفرغ}"; Flags: nowait postinstall skipifsilent
