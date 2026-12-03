# 推送到 GitHub 说明

仓库已建好：`https://github.com/YamiZhao123/Astock-main-wave`（空仓库，Public）

本压缩包包含完整 git 仓库（含 5 个 commit 历史），解压后**一条命令**即可推送。

## 方法 A：本地 git 推送（推荐）

```bash
# 1. 解压（Windows 用资源管理器解压即可）
unzip Astock-main-wave.zip

# 2. 进入目录
cd 主升浪选股

# 3. 推送（会弹出 GitHub 登录窗口，用浏览器授权即可）
git push -u origin main
```

Windows 用户：在文件夹空白处右键 → "Open in Terminal"，执行 `git push -u origin main`。
首次推送会弹出 GitHub 登录窗口，用你的账号授权即可（你在浏览器已登录，通常一键确认）。

## 方法 B：GitHub 网页上传（无 git 环境时）

1. 打开仓库页面 → 点 **Add file** → **Upload files**
2. 把解压后 `主升浪选股` 文件夹里的内容（`.gitignore`、`README.md`、`LICENSE`、`requirements.txt`、`run_scan.py`、`main_wave/` 整个文件夹）拖进去
3. 点 **Commit changes**

> 提示：`.git` 文件夹不用上传（那是 git 历史，网页上传用不到）。

## 推送后验证

打开 `https://github.com/YamiZhao123/Astock-main-wave`，应看到 `main_wave/` 目录、`run_scan.py`、`README.md` 等文件，README 会显示为仓库首页说明。
