# The launcher for Windows

**You need**
- Windows 10 or 11
- Happy Dungeons (CUSA09120), version **01.15**, as a folder with `eboot.bin` in it
- shadPS4 **0.22.0** or newer

You don't need to install patches or change shadPS4's settings. The launcher does that.

There are two versions: one for everybody, and one that plays only on Takoroka's server.

## 1. Unpack and open

Put the launcher in a folder where it can stay, then open it. Windows may say "Windows protected your PC" because the launcher isn't signed. Click **More info**, then **Run anyway**.

## 2. The game and shadPS4

If you already use shadPS4 and its own launcher, both are usually found by themselves. If something is missing, it is listed under **Before you play**:

- **Game:** click **Choose the game...** and pick `eboot.bin` in your Happy Dungeons folder. If your update is in a separate folder (`CUSA09120-UPDATE` or `CUSA09120-patch`), leave it next to the game folder and pick the `eboot.bin` in the **main** folder.
- **shadPS4:** click **Get shadPS4** and download the Windows file (`win64-sdl` in its name). Then click **Choose the file...** and pick that ZIP. You don't have to unpack it. If you already have shadPS4, pick `shadPS4.exe` instead.

You only do this once. To change it later, open **More** and use **Change the game folder...** or **Change shadPS4...**.

## 3. Players

- **Online:** click **Sign in**. Enter your name and password, or choose a new name and password and click **I am new**. If it asks for the address of the server's friends page, the person who runs the server can give it to you. The launcher for Takoroka's server knows it already.
- **Offline:** just type a name. (The version for Takoroka's server is online only.)
- For more players on the same PC, click **Add a player on this PC**, up to four.

Use a password that you use nowhere else: shadPS4 keeps it readable on your PC.

## 4. Play

Choose your resolution and frame rate, then press **Play**. The launcher sets the extra memory for you.

## Everything in one folder

The launcher also looks in its own folder, so this works without choosing anything:

```
Happy Dungeons\
  HappyDungeonsLauncher.exe
  Add to Steam.bat
  CUSA09120\            the game
  CUSA09120-UPDATE\     the update, if it is separate
  shadPS4\              shadPS4.exe and its files
  HappyDungeonsData\    optional, an empty folder you make
```

With `HappyDungeonsData` there, your settings, logins and offline saves stay in that folder too. For Takoroka's server, name it `HappyDungeonsData Takoroka`. Create it **before** you first open the launcher. It holds your password, so never share it. Without it, everything lies in `%LOCALAPPDATA%`, in a folder whose name begins with `HappyDungeonsResurrected`.

## Steam

Double-click `Add to Steam.bat`. Steam closes for a moment, and then the game is in your library. Don't move the launcher afterwards, or Steam won't find it.
