# DSH Desktop 接入指引（@langhuan/dsh-plugin）

> 面向 DSH Desktop（Electron 壳）用户：把 LangHuan 插件装进 desktop profile，
> 让 LangHuan 技能群的模型运营商/角色/key 环境变量名在 DSH 体系里统一配置。
>
> **重要前提**：`profiles/desktop` 被 CLI 保留——`dsh` 拒绝针对 desktop 的
> 启动/dump/plugin 管理（`error: profile "desktop" is managed exclusively by
> the Electron application`）。因此全程**走文件编辑，不要用 `dsh plugin`
> 子命令**，也绝对不要在 Desktop 运行中时改动它的包目录。

## 步骤

### 1. 完全退出 DSH Desktop

托盘/菜单里退出，确保没有 dsh 服务进程占用 profile 目录
（任务管理器确认无 `dsh Desktop` / `dsh` 相关进程）。

### 2. 安装插件包

```bash
# Git Bash 中执行；<LANGHUAN_REPO> 换成你的 LangHuan 仓库实际路径
# （本机示例：D:/opt/dev/LangHuan；Ubuntu 示例：~/opt/dev/LangHuan）
cd ~/.dsh/profiles/desktop
pnpm add <LANGHUAN_REPO>/dsh-plugin
```

（若日后插件发布到 npm，此步等价于 `pnpm add @langhuan/dsh-plugin`——
仍须在 profile 目录内手动执行 pnpm，因为 `dsh plugin --profile desktop`
会被 CLI 拒绝。）

两种形态 providers.json 同步都可用，但**图形设置卡片只有 canonical 形态才有**
（服务端注册 settings 命名空间依赖 schemastery schema）：

- **link: 安装（上面的命令）**：文件夹被链接进 profile，插件回退到内置的
  零依赖 Standard Schema 做配置校验/默认值——已实测可正常加载落盘，
  但设置页不出现 LangHuan 卡片；
- **tarball 安装（canonical schema，推荐 Desktop 使用）**：
  `cd <LangHuan 仓库> && npm pack -w dsh-plugin`（或 `npm pack` 于
  `dsh-plugin/` 目录内）得到 `langhuan-dsh-plugin-0.1.0.tgz`，然后
  `pnpm add <tarball 路径>`。插件实体落在 profile node_modules 内，
  经 DSH 的 profiles 级共享 node_modules 解析宿主 schemastery，
  使用与内置插件相同的 `z.object` schema，设置卡片可用。

### 3. cordis.patch.yml 追加花名册行（仅首次安装需要）

编辑 `~/.dsh/profiles/desktop/cordis.patch.yml`，在顶层数组末尾追加
（新条目必须用 `- insert:` 包装——普通的 `- id:` 行只能修改已存在的条目）：

```yaml
- insert:
    - id: langhuan
      name: '@langhuan/dsh-plugin'
      config:
        annotationProvider: deepseek
        decisionProvider: deepseek
        # providers: {...}  # 需要改运营商入口时按 README「修改运营商配置」整段列出
```

`config` 整段可省略（走出厂默认：11 预置 + deepseek/deepseek 角色 + `~/.agents/skills`）。

> **⚠️ 重复条目事故（2026-11-07 实机踩坑）**：0.2.x 上设置卡片保存时，
> Host 会自行把配置物化为 `cordis.patch.yml` 里一条**带 config 的普通
> `- id: langhuan` 条目**。若此前手动加过 `- insert:` 花名册行，就会出现
> 两个同 id 条目——cordis reconcile 直接失败，**插件静默不被加载**
> （无 crash 日志，症状是重启后卡片消失、providers.json 不再同步）。
> 对策：首次安装加一次即可；一旦发现重复，**完全退出 Desktop** 后删除
> 手动 insert 块（保留 Host 写入的带 config 条目）。判断插件是否活着，
> 看 `~/.langhuan/dsh-plugin.log` 的 boot/attach 诊断行（插件自带，不依赖
> 宿主日志通道）。POSIX 下目录/文件收紧为 0700/0600；单文件超过 256 KiB
> 自动轮转为 `dsh-plugin.log.1`，仅保留一份旧日志。诊断只记录错误类型和代码，
> 不记录完整异常堆栈；日志不可写不会阻断宿主启动。

### 4. 启动 Desktop 并验证

1. 启动 DSH Desktop；
2. 打开 **设置 → 插件 → 插件配置**——「LangHuan 模型运营商」卡片出现
   （运营商表格编辑、标注/决策角色下拉、apiKeyEnv 只读展示；
   卡片由插件自带的浏览器半侧渲染，前提见 README「图形设置卡片」）；
3. 展开卡片改一项（如启用 minimax 填模型）→ 保存——值写入
   `~/.dsh/settings.yaml` 的 `langhuan:` 段（user section；
   cordis.patch.yml 保持出厂默认层不动），插件无重启重同步；
4. 打开 `~/.agents/skills/langhuan-lit-scout-harvester/config/providers.json`
   确认内容已同步（snake_case，与 Python 侧出厂格式逐字节一致）。

### 5. 配置模型与 key

1. **图形卡片（推荐）**：设置 → 插件 → 插件配置 → LangHuan 卡片；保存写
   `~/.dsh/settings.yaml`（`langhuan:` 段），优先级高于 cordis.patch.yml 出厂层；
2. **配置文件**：编辑 desktop 的 `cordis.patch.yml` 里 `langhuan` 行的 config
   （保存后重启 Desktop 生效）——作为出厂默认层保留；
3. **key 值**：在 `~/.agents/skills/langhuan.env` 填对应环境变量
   （如 `DEEPSEEK_API_KEY=sk-...`）——单一事实来源，经硬链接分发给全部
   langhuan-* 技能；DSH 会话用 key 时把该文件导出进进程环境。

## 回滚

删除 `cordis.patch.yml` 里的 `langhuan` 行，并在 profile 目录
`pnpm remove @langhuan/dsh-plugin`；providers.json 保留最后同步的内容
（Python 侧可独立继续维护，不受影响）。

## 排错

| 现象 | 排查 |
|---|---|
| 日志无 `[langhuan]` 行 | 花名册行缩进/顶层数组位置是否正确；`pnpm why @langhuan/dsh-plugin` 确认包装进 profile |
| 重启后卡片消失、`~/.langhuan/dsh-plugin.log` 无 boot 行 | 典型为 cordis.patch.yml 出现**两个同 id langhuan 条目**（手动 insert + Host 保存物化）；完全退出 Desktop 后删手动 insert 块 |
| 卡片在但改配置 providers.json 不更新 | 看 `~/.langhuan/dsh-plugin.log`：`ATTACH-OK path=...` 是否出现、`SYNC-OK` 的 trigger 与 changed 值 |
| `[langhuan] 配置校验: ...` / `INVALID_INPUT` | 角色指向无效，或 enabled 条目 endpoint 非 http(s)、端口越界、stdio 传端口；按报错改 cordis.patch.yml。非法配置不会覆盖 providers.json |
| `providers.json 落盘失败` | `skillsDir` 是否指向正确技能目录；目录写权限 |
