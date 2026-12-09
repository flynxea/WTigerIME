# WTigerIME

跨平台 Rime 输入法配置仓库（macOS 鼠须管 / Windows 小狼毫 / Android CyIME）。  
以 **极点86五笔（80% 主力）+ 万象 Base 拼音（20% 混输 & 备用纯拼音）** 为核心，通过 Lockfile 锁定上游版本并按清单增量装配，不修改上游任何源码，公开配置与私有词库完全分离。

## 核心特性

- **极点86五笔 + 万象 Base 拼音深度混输（`wtiger_wubi_pinyin`）**：
  - **前 2 码纯五笔简码**：过滤拼音与英文候选、隐藏补全注释，且 `^[a-z]{1,2}$` 不入动态调频，一二级简码顺序永不打乱。
  - **第 3 码起混入万象拼音**：挂载万象 `Base` 词库与 `wanxiang-lts-zh-hans.gram` 语法模型；五笔候选同步提示末笔识别码/补全码；拼音候选仅对**单字及五笔词库已有词条**显示干净五笔码，拼出的长句不显示。
  - **智能四码唯一自动上屏 + 五码顶字上屏**：基于 419 个标准普通话全拼音节前缀精准判断——满 4 码五笔唯一且非合法全拼前缀（如 `kwgg`、`wqvb`）时直接自动上屏；4 码存在重码但首选为五笔非拼音词（如 `ukjg`）时，继续敲第 5 键（且不构成英文词前缀）自动将首选顶上屏并开启新词；遇到合法全拼前缀（`gong`/`niha`/`beij`/`xion`）或英文前缀（`pytho`）绝不误顶。
  - **五笔关闭整句，自动造词上限 5 字**：避免五笔整句抢占长拼音候选，同时防止 6～10 字口水半句污染用户词库。
  - **统一双向自动造词**：无论五笔、拼音还是混打出来的 2～5 字常用新词（确认 2 次防口水词），自动按 86 规则与万象最高频带调读音同步写入五笔和万象两个 `.userdb`。
  - **实用扩展**：集成万象 Emoji（中文词直出，`F4` / `Ctrl+\`` 选单可开关，也支持 `` `emoji?关键词 `` 模糊搜）、数字后小数点/冒号自动半角（`digit_separators`）、反引号 `` ` `` 引导工具（`` `fh `` `` `jt `` `` `sx `` `` `cy `` `` `help ``、`` `sym?关键词 `` 模糊搜符号、`` `rq ``/`` `sj `` 日期时间，彻底解放 `/` 路径直出）、`R1234` 金额大写、`V1+2*3` 超级计算器（仅 `V` 后接数字/括号/正负号触发，不拦截 `Vim`/`Vscode`）。
  - **三层英文支持**（复用万象 7.3 万词英语库 + 7.1 万词精准英译中）：小写第 3 码起完整英文词直出（零补全干扰）；首字母大写自动开启英文渐进补全并保持首字母大写（前两位大写则全大写，支持数字键/`;`选词，未收录词原样直出）；`+` 前缀（如 `+algo`）开启英文补全 + 精确整词英译中释义。
  - **跨平台键位**：每页 6 候选，分号 `;` 选第 2 候选，`[ ]` 与 `- =` 翻页，保留 Emacs 光标键；macOS 关闭 Rime 内置修饰键切中英（交由系统/第三方工具），Windows 自动装配为单按左 `Ctrl` 上屏编码并切中英文（`overlay/platform/{macos,windows}.yaml`）。
- **备用纯万象 Base 拼音（`wanxiang`）**：完整保留声调/笔画/部件反查辅筛，同时作为 Android **CyIME** 导入包基础。
- **零侵入式上游管理**：通过 `upstream.lock.json` 记录上游仓库地址、版本与 SHA-256，运行 `scripts/assemble.py` 自动拉取、缓存、装配，升级上游零 Git 冲突。

## 快速部署

### macOS（鼠须管 Squirrel）
```sh
./scripts/deploy_mac.sh
```
默认开启 `--link-overlay`，将 `overlay/` 中的个人配置单文件软链至 `~/Library/Rime`，改完保存直接重新部署即可生效；若存在 `~/MyDicts`，会自动编码私有词表并配置 `installation.yaml` 的 `sync_dir`。

### Windows（小狼毫 Weasel）
```powershell
.\scripts\deploy_win.ps1
```

> 也可直接从 GitHub Releases 下载自动打包好的 `WTigerIME-macos.zip`、`WTigerIME-windows.zip`（搭配 `wanxiang-lts-zh-hans.gram`）开箱即用。

### Android（CyIME）
生成 CyIME 导入包（已内置 `language: zh` 声明）：
```sh
python3 scripts/assemble.py --pack-cyime dist/WTigerIME-cyime.zip --private-repo ~/MyDicts
```
在 CyIME 中进入 **设置 → 扩展 → 已安装 → 导入方案** 导入生成的 ZIP，并一并导入 `wanxiang-lts-zh-hans.gram` 语法模型即可绑定九键/26键与声调/笔画辅助码。

## 升级上游版本

```sh
# 单独或全部刷新 upstream.lock.json
python3 scripts/assemble.py --update-lock jidian
python3 scripts/assemble.py --update-lock wanxiang
python3 scripts/assemble.py --update-lock all
```

## 私有仓库配合（`~/MyDicts`）

- `~/MyDicts/dicts/words.txt`：统一手工词表，只需写中文词，部署时自动生成五笔四码与拼音编码。
- `~/MyDicts/dicts/shortcuts.txt`：自定义非标准简码短语。
- `~/MyDicts/dicts/drop.txt`：基础静态词库的顽固重码词屏蔽/降权表（支持按编码隐藏或沉底）。
- `~/MyDicts/sync/<设备名>/`：通过 Rime「同步用户资料」在 Mac/Windows 之间以纯文本快照无损合并自动造词与词频。
- 一键同步脚本：`./scripts/sync_mac.sh [--push]`（macOS）与 `.\scripts\sync_win.ps1 [-Push]`（Windows）。

## 致谢上游

- [KyleBing/rime-wubi86-jidian](https://github.com/KyleBing/rime-wubi86-jidian)
- [amzxyz/rime-wanxiang](https://github.com/amzxyz/rime-wanxiang)
- [amzxyz/RIME-LMDG / rime-wanxiang-data](https://github.com/amzxyz/rime-wanxiang-data)
