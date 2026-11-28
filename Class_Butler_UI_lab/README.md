# 班务助手 · Codex「光与秩序」独立 UI 演示

本目录是独立演示前端与隔离运行副本，不修改仓库根目录的既有业务代码。

## 结构

- `Class_Butler-main/`：用于独立演示的业务源码快照。
- `liquid-glass-demo/`：Codex「光与秩序」视觉资源、浏览器查看器与原服务透明代理。
- `design-reference/codex-light-order/`：参考资源、接入说明及复刻要求。
- `specs/light-and-order/`：需求规格。
- `docs/codex-light-order/`：验收说明与同视口截图。

## 资源加载

演示代理按参考页顺序注入：

1. `liquid-glass.css?v=4`
2. `studio-controls.css?v=3`
3. `studio-controls.js?v=3`
4. `liquid-glass.js?v=3`
5. `stable-actions.js?v=4`

旧的 `light-order` 主题不再加载，也不在活动资源目录中。

## 登录模式角色初始化

`Class_Butler-main/server/apps/console/templates/console/chat_shell.html` 与
`login_base.html` 输出两个只读展示属性：

- `data-ui-admin`
- `data-ui-class-roles`

`liquid-glass.js` 据此按 `admin > teacher > monitor > student` 初始化工作空间标签。
这些属性不参与 Django 权限判断、表单提交或数据范围。

## 本地运行

1. 安装 `Class_Butler-main/server/requirements.lock` 中的运行依赖。
2. 为独立演示指定单独的 SQLite 文件和账号文件，并执行迁移与演示数据初始化。
3. 在 `Class_Butler-main/server` 启动 Django 业务端（默认演示端口 `8010`）。
4. 在 `liquid-glass-demo` 启动代理：

```bash
python server.py --port 8020
```

5. 查看器地址为 `http://127.0.0.1:8020/__demo__/`，无查看器登录入口为 `http://127.0.0.1:8020/`。

公网发布时使用 `CLASS_DEMO_PUBLIC=1` 启动，可关闭查看器和角色切换接口。

## 安全说明

- 仓库不包含演示账号文件、SQLite 数据库、Cookie、隧道凭据或真实用户数据。
- 演示账号由使用者在本地独立生成。
- 角色标签仅用于显示，不参与授权。

## 验收记录

- 七账号角色标签：`admin / teacher / monitor / student` 全部通过。
- 关键视觉计算样式与参考页差异为 0。
- 旧 `light-order` 资源数为 0，`window.LightOrder` 为 undefined。
- 详细记录见 `docs/codex-light-order/验收说明.md`。