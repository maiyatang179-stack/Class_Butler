"""delivery app 仅保留历史迁移。

微信网关时代的数据模型（InboxEvent/OutboundJob/GatewaySession/Issue/ReplyChoice）
已随 0008 迁移删除；本模块不再定义运行时模型，app 容器与历史迁移保留，
保证空库和现有库都可以正常完成迁移。
"""
