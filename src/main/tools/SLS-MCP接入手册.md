# SLS MCP 接入手册(Claude Desktop / macOS)

> 目标:让 Claude Desktop 通过官方 SLS MCP Server 用自然语言查日志、诊断告警。
> 架构:Claude Desktop → stdio → `alibabacloud-sls-mcp-proxy`(uvx 本机运行)→ 用阿里云 CLI Profile 里的 OAuth 凭证 → SLS OpenAPI。
> 全程 11 个只读工具:资源发现 / 日志查询分析 / 告警诊断,不改任何告警状态。

## 分工说明

三件事必须在你自己的 Mac 上做(装软件、OAuth 登录、改 Claude 配置),Claude 无法代劳;
Claude 负责的事:铺好每一步的命令与菜单路径、连上后验证、之后的日常查询使用。

---

## 1. 前置检查

```bash
aliyun version          # 需 ≥ 3.3.0,没有或版本低则走第 3 步安装
which uvx               # 没有 uv 则走第 3 步安装;有则记下绝对路径备用
```

## 2. 阿里云控制台操作(RAM 管理员,一次性;公司已配置过可跳过)

### 2.1 安装 OAuth 官方应用

1. 浏览器打开 RAM 控制台:https://ram.console.aliyun.com/
2. 左侧导航:**集成管理 → OAuth 应用(公测)**
3. 切换到 **第三方应用** 页签
4. 列表中如果没有 `official-cli`:点 **安装官方应用** → 选 **官方 CLI** → 确定安装

### 2.2 分配身份(把你加进授权列表)

1. 点击 `official-cli` 应用进入详情页
2. 切换到 **分配** 页签
3. 点 **创建分配** → 选择你的 RAM 用户(或角色)→ 确定

### 2.3(如无权限)给 RAM 用户授 SLS 只读权限

1. 左侧导航:**身份管理 → 用户**
2. 点你的 RAM 用户 → **权限管理** 页签 → **新增授权**
3. 搜索并选择 `AliyunLogReadOnlyAccess`(只读,最小权限)→ 确定

## 3. 本地安装(macOS)

```bash
# uv(提供 uvx 命令)
brew install uv
# 或官方脚本: curl -LsSf https://astral.sh/uv/install.sh | sh

# 阿里云 CLI(官方一键脚本)
sudo /bin/bash -c "$(curl -fsSL https://aliyuncli.alicdn.com/install.sh)"
# 或 brew install aliyun-cli

aliyun version   # 确认 ≥ 3.3.0
which uvx        # 记下路径,如 /opt/homebrew/bin/uvx 或 ~/.local/bin/uvx
```

## 4. OAuth 登录(不需要 AccessKey)

```bash
aliyun configure --mode OAuth
```

- 会自动弹浏览器 → 用你的 RAM 用户登录(公司走 SSO 就从企业登录入口进)→ 同意授权
- Region 填 `cn-hangzhou` 即可:SLS MCP 免地域访问,不影响能访问的 Project 范围
- Profile 默认 `default`;多账号用 `aliyun configure --mode OAuth -p 自定义名`
- 完成后 `aliyun configure list` 可看到凭证

## 5. 加进 Claude Desktop

1. 打开 Claude Desktop:**设置 → 开发者 → 编辑配置(Edit Config)**
2. 在打开的 JSON 里**合并**(不要出现两个根对象)以下内容:

```json
{
  "mcpServers": {
    "alibabacloud-sls": {
      "command": "uvx",
      "args": ["alibabacloud-sls-mcp-proxy@latest", "--profile", "default"]
    }
  }
}
```

3. 若第 1 步 `which uvx` 有输出,建议直接用绝对路径填进 `command`(GUI 应用不继承终端 PATH,这是最常见的启动失败原因)
4. 若用了自定义 Profile 名,`args` 里的 `default` 同步替换

## 6. 重启与验证

1. **完全退出** Claude Desktop(Cmd+Q)再重新打开
2. **新开一个对话**(旧会话不会自动带上新连接器)
3. 输入:`列出我可以访问的 SLS Project` —— 能返回列表即接入成功

## 7. 常见问题

| 现象 | 处理 |
|---|---|
| 启动报 uvx not found | `command` 改用 `which uvx` 的绝对路径 |
| OAuth 登录报无权限/找不到应用 | 第 2 步管理员配置未完成,找 RAM 管理员 |
| 连上了但查不到某个 Project | 该 RAM 用户缺对应 SLS 权限,走 2.3 授权 |
| 想调试工具与参数 | `npx -y @modelcontextprotocol/inspector@latest -- uvx alibabacloud-sls-mcp-proxy@latest --profile default` |
| 多账号/多环境 | 每个账号建一个 Profile,配置里加多个 mcpServers 条目,`--profile` 各自指定 |

## 参考

- 官方文档:SLS MCP Server https://help.aliyun.com/zh/sls/sls-mcp-server
- Claude Desktop 3P 部署的 MCP 说明:https://claude.com/docs/third-party/claude-desktop/managed-mcp-servers
