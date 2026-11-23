# 班务助手

班务助手是独立的班级协作网站。学生登录进入个人待办；老师和学委登录进入授权班级列表。同一账号可以在不同班级承担不同角色。

## 本地启动

在 server 目录安装 requirements.lock 中的依赖，执行 `python manage.py migrate`、`python manage.py createsuperuser`，然后运行 `python manage.py runserver 127.0.0.1:8000`。用浏览器访问 http://127.0.0.1:8000/ 。

1. 管理员在 /admin/ 创建用户与班级。将 Student 的 web_user 关联到学生账号，用 Membership 指定班级及教学小组。对老师和学委，在 ClassRole 中选择 web_user、班级和负责人或发布人角色。每条授权只作用于该班。
2. 在班级群中聊天。授权发布人点击“@班务助手”，输入事项和截止日期，核对接收范围与时间后确认发布。AI 使用 server/.env 的 MODEL_BASE_URL、MODEL_NAME 和 MODEL_API_KEY；数据库保存的 API Key 由独立加密密钥 MODEL_KEY_ENCRYPTION_KEY 保护（生成命令见 docs/启动说明.md，更换后需在 AI 设置页重新填写 API Key）；信息不全时可在预览页手工补充。
3. 学生在“我的待办”或群内通知卡确认收到、标记完成。管理者从通知详情查看应收名单、完成数，或催办未完成人员。
4. 开启设备提醒时，网站需要 WEB_PUSH_PUBLIC_KEY、WEB_PUSH_PRIVATE_KEY（同一组 P-256 VAPID 密钥，URL 安全 Base64 编码）、WEB_PUSH_SUBJECT，另开终端运行 `python manage.py run_web_reminders`。浏览器需允许通知，并通过 HTTPS 或 localhost 访问。未订阅的学生仍可查看站内待办及提醒。

已有数据库执行增量迁移即可。历史微信网关保留在 gateway 目录；网站的群聊、发布、待办及回执可以独立运行。

## 课堂分组与任务跟进

每班可启用一套课堂分组方案，负责人或授权发布人可以发起自选、指定成员、锁定自选与结束本轮。学生只能参与所在班的自选方案。通知按发布时的学生和小组保存快照，修订和后续课堂换组保留原接收名单。历史方案提供成员查询。

网站助手后台由 run_web_reminders 持续运行，负责 @ 请求、群内进度和设备推送。模型处理失败时，原消息提供重试及人工核对入口。生产环境应使用 Compose 的 worker 服务或进程管理器保持后台运行。浏览器设备推送需要 HTTPS、设备授权与有效的 VAPID 配置。
