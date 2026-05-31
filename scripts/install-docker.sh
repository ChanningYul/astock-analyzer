#!/usr/bin/env bash
set -euo pipefail

if docker info >/dev/null 2>&1; then
  echo "Docker 已可用：$(docker --version)"
  docker compose version
  exit 0
fi

if ! command -v sudo >/dev/null 2>&1; then
  echo "错误：需要 sudo 权限安装 Docker" >&2
  exit 1
fi

if sudo docker info >/dev/null 2>&1; then
  echo "Docker 已安装：$(sudo docker --version)"
  sudo docker compose version
  exit 0
fi

echo "==> 在 Ubuntu 上安装 Docker Engine 与 Compose 插件..."

sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg

sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

source /etc/os-release
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

sudo systemctl enable --now docker

sudo mkdir -p /etc/docker
if [[ ! -f /etc/docker/daemon.json ]]; then
  echo '{
  "registry-mirrors": [
    "https://docker.m.daocloud.io",
    "https://docker.1panel.live",
    "https://hub.rat.dev"
  ]
}' | sudo tee /etc/docker/daemon.json >/dev/null
  sudo systemctl restart docker
  echo "已写入 /etc/docker/daemon.json 镜像加速配置"
fi

CURRENT_USER="${SUDO_USER:-$USER}"
if [[ -n "$CURRENT_USER" && "$CURRENT_USER" != "root" ]]; then
  sudo usermod -aG docker "$CURRENT_USER" || true
  echo "已将用户 ${CURRENT_USER} 加入 docker 组。"
  echo "若希望免 sudo 运行 docker，请重新登录 shell 后生效。"
fi

echo "Docker 安装完成："
sudo docker --version
sudo docker compose version
