# Skyward Recovery — 一加 Ace 7 (PYF110 / ossi) 适配源码说明

本源码基于 [kxob/Skyward_PMS110](https://github.com/kxob/Skyward_PMS110)（v0.6.1）适配修改，已在一加 Ace 7（`PYF110_17.0.0.154(CN01)`，Android 17，伪回锁 `efisp`）真机验证通过：**显示、触屏、锁屏密码解密 `/data`、Root ADB、MTP 均正常可用**。

## 相对上游的主要改动

1. **`devices/ossi.toml`**：机型标识调整为 `OnePlus Ace 7`（`PYF110` 与 `PMS110` 共享 `canoe` / `ossi` 平台配置）。
2. **`crates/skyward-pack/src/avb.rs` & `crates/skyward-pack/src/main.rs`**：
   - 新增 `--vbmetafixed` 参数（`avb::footed_with_stock_vbmeta`）：保留原厂 `recovery.img` 中完整的已签名 `AVB0` vbmeta 块（如 Ace 7 原厂 2240 字节 RSA-4096 块）并更新末尾 `AVBf` footer，直接产出适配伪回锁（`efisp`）设备的镜像，避免启动或进入 Recovery 时触发 900E。
3. **`scripts/repack_ace7_pyf110.py`**：
   - 独立 Python 快速打包脚本（实机救砖使用的同款方案）：无需重新编译 Rust，可直接从任意已编译好的 Skyward `ossi` 镜像提取 Skyward 二进制与字体，重新合入一加 Ace 7 原厂 `recovery.img`（自动剥离冲突的 `BUILD_VERSION` 属性以支持 KeyMint 解密、禁用 300s `phoenix_recovery` 看门狗、可选修补 `PYF110` `user` 版 `adbd` 实现免授权 Root ADB，并应用 `vbmetafixed`）。

## 方式一：从源码完整编译（Rust + Android NDK）

```bash
# 1. 编译手机端 skyward 与 skyward-system-init
cargo ndk -t arm64-v8a --platform 30 build --locked --release -p skyward
RUSTFLAGS="-C target-feature=+crt-static" cargo ndk -t arm64-v8a --platform 30 build --locked --release -p skyward-system-init --target-dir target/system-init

# 2. 编译宿主机打包器 skyward-pack
cargo build --locked --release -p skyward-pack

# 3. 打包 Ace 7 伪回锁专用 vbmetafixed Recovery
./target/release/skyward-pack recovery \
  --stock /path/to/PYF110_stock_recovery.img \
  --binary target/aarch64-linux-android/release/skyward \
  --system-init target/system-init/aarch64-linux-android/release/system-init \
  --config devices/ossi.toml \
  --font resources/fonts/MiSansVF.ttf \
  --mono resources/fonts/KirkMono-Regular.ttf \
  --mono-license resources/fonts/KirkMono-OFL.txt \
  --vbmetafixed \
  --out skyward_ace7_PYF110_vbmetafixed.img
```

## 方式二：零编译快速适配新版本 Ace 7 原厂 `recovery.img`

```bash
python3 scripts/repack_ace7_pyf110.py \
  --stock /path/to/PYF110_stock_recovery.img \
  --skyward-img /path/to/skyward-v0.6.1-ossi-PMS110_17.0.2.301-vbmetafixed.img \
  --device-toml devices/ossi.toml \
  --patch-pyf110-adbd \
  --out skyward_ace7_PYF110_vbmetafixed.img
```

## 注意事项
- Windows 下若同时开启 MTP 与 ADB 导致电脑无法识别 ADB，请在 Skyward 设置中关闭 MTP、仅保留 ADB。
- 伪回锁（`efisp`）设备请务必使用 `--vbmetafixed` 生成的镜像。
