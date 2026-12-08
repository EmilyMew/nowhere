# 用 ChatGPT 连接乌有乡

远程服务在 `/mcp` 提供 FastMCP 2 Streamable HTTP。域名由部署平台分配，或使用自己的域名。ChatGPT 连接时选择 OAuth，填写完整的 HTTPS 地址，如 `https://nowhere.example.com/mcp`。示例域名需替换。原有的 `nowhere`、`nowhere --web` 和 `nowhere --web-only PORT` 入口继续可用。

## 身份与配置

准备一个支持 OAuth 授权码流程、PKCE S256、授权服务器发现和 RS256 JWT 访问令牌的身份提供商。为这个服务注册 API 资源，标识符使用公网 MCP URL（包含 `/mcp`）。在提供商注册 ChatGPT 客户端，使用 ChatGPT 配置页给出的回调地址，保存生成的 client ID 和所需的 client secret。授权服务器应对这个资源签发含 `iss`、`aud`、旅者的稳定 `sub` 和 `exp` 的访问令牌。如果设置了 scopes，在提供商给客户端授权相同的 scopes。

以下是部署平台或 Docker 的环境变量文件示例。将身份提供商的 issuer 与 JWKS 地址替换成实际值，issuer 保留提供商公布的路径和尾斜线。将示例 subject 替换成授权服务器为该用户签发的 `sub`。

```dotenv
NOWHERE_PUBLIC_URL=https://nowhere.example.com
NOWHERE_OAUTH_ISSUER=https://login.example.com/
NOWHERE_JWKS_URI=https://login.example.com/.well-known/jwks.json
NOWHERE_TRAVELERS={"user-id-from-issuer":"traveler-one"}
NOWHERE_REMOTE_HOME=/data
PORT=8000
```

`NOWHERE_OAUTH_SCOPES` 可选，多个值用空格分隔。网关在 `/.well-known/oauth-protected-resource/mcp` 公布资源和授权服务器，按签名、issuer、audience、有效期、所需 scopes 和 subject 名单验证访问令牌。每个 subject 对应一个唯一的本地目录名，可使用小写字母、数字、连字符和下划线。保留稳定映射，已有存档的目录名只分配给原旅者。

## 启动

**uvx**　从本 PR 或合并后的仓库检出代码，把上面的变量导出到 shell，并把 `NOWHERE_REMOTE_HOME` 指向当前用户可写的持久目录。运行：

```bash
uvx --from . nowhere-http --host 0.0.0.0 --port 8000
```

安装包后也可运行 `python -m nowhere.remote_server --host 0.0.0.0 --port 8000`。远程入口支持 Linux/macOS，使用 POSIX 文件锁。在自有服务器上，让 HTTPS 反向代理将该域名下的请求转发至此端口，包括 `/.well-known/`。

**Docker**　将示例变量及其实际值保存为 `remote.env`。下面将本地端口绑定到回环地址，供同机 HTTPS 反向代理使用：

```bash
docker build -t nowhere-mcp .
docker volume create nowhere-journeys
docker run -d --name nowhere --restart unless-stopped \
  --env-file remote.env -p 127.0.0.1:8000:8000 \
  -v nowhere-journeys:/data nowhere-mcp
curl --fail http://127.0.0.1:8000/healthz
```

**云部署**　例如在 Render 创建一个 Docker Web Service，选择本仓库对应的分支，保留镜像的启动命令。使用支持持久磁盘的实例，挂载目录填 `/data`，确保服务用户 UID 10001 对挂载目录有写权限。配置上面的环境变量，使用平台的 HTTPS 域名作为 `NOWHERE_PUBLIC_URL`，健康检查路径填 `/healthz`。运行一个实例、一个 ASGI worker。Render 支付方案与磁盘条件见[持久磁盘文档](https://render.com/docs/disks)。

健康接口会 ping 各旅者的游戏进程，全部响应时返回 HTTP 200 和 `{"status":"ok"}`。公网探测可运行 `curl --fail "$NOWHERE_PUBLIC_URL/healthz"`。随后用 ChatGPT 创建私有 MCP 连接，填入 MCP URL 和 OAuth 客户端信息，登录后应能看到原有工具。详见 [ChatGPT 连接说明](https://developers.openai.com/plugins/deploy/connect-chatgpt)。

## 旅程与存档

网关为名单中的每位旅者启动一个独立的 stdio 游戏进程，适合个人或少量旅者。每个进程有自己的 WorldState、随机数生成器、锁和 `NOWHERE_HOME`。同一用户从几个会话连接会进入同一旅程，工具调用串行执行。不同用户可同时行动，也可各自使用相同的路标名。游戏内的门牌或地名只影响游戏。

存档位于 `$NOWHERE_REMOTE_HOME/travelers/<目录名>/`。服务重启后用 `continue_journey` 恢复上次位置。备份整个目录，包含当前和旧旅程、路标、明信片、地方记忆以及可能生成的明信片图片。每个存储卷同时只运行一个网关，重复启动会在写入前失败。

**从 stdio 搬家**　关闭写入该存档的游戏、观察器和目标网关，保留原目录备份。将旧 `NOWHERE_HOME`（默认 `~/.nowhere`）完整复制到一个全新的目标目录。若旧版启用过可选海报功能，另将旧安装的 `nowhere/static/postcards/` 复制到目标目录内的 `postcard-images/`。将目标目录归属设为服务账户，配置该目录对应的 subject，再启动网关并调用 `continue_journey`。

`nowhere --web` 仍为本地 stdio 旅程提供实时网页观察。远程网关只提供 MCP、OAuth 资源发现和健康检查。远程旅程如需实时网页观察，当前版本尚未提供此入口。

## 复现验证

从项目根目录运行：

```bash
python -m pip install .
python -m unittest discover -s tests -p test_remote_mcp.py
```

测试通过回环 HTTP 使用临时 JWKS 和签名令牌，同时连接两位旅者，运行原始 stdio 游戏进程。它比较 stdio 与 HTTP 工具清单，核对工具结果、步行坐标、同名路标、重连、重启、旧存档导入和认证失败响应。游戏的外部天气与电台可使用既有离线回退。
