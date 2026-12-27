#!/usr/bin/env python3
"""
Fast repacker for OnePlus Ace 7 (PYF110) Skyward Recovery (vbmetafixed).

Extracts Skyward runtime assets from a prebuilt Skyward ossi recovery image
(e.g. skyward-v0.6.1-ossi-PMS110_*.img) and packs them onto a stock OnePlus
Ace 7 (PYF110) recovery.img, stripping conflicting BUILD_VERSION props,
disabling OPLUS phoenix_recovery 300s watchdog, optionally patching user-build
adbd for root/no-auth ADB, and preserving the stock signed AVB0 block
(vbmetafixed) for pseudo-relocked (efisp) bootloaders.

Requires: python3, lz4 (CLI in PATH).
"""

import argparse
import hashlib
import pathlib
import struct
import subprocess
import tempfile


def parse_cpio(buf: bytes):
    entries = []
    off = 0
    while off < len(buf):
        hdr = buf[off:off + 110]
        assert hdr[:6] == b"070701", f"Bad CPIO magic at {off}: {hdr[:6]!r}"
        vals = [int(hdr[6 + i * 8:14 + i * 8], 16) for i in range(13)]
        ino, mode, uid, gid, nlink, mtime, filesize, devmaj, devmin, rdevmaj, rdevmin, namesize, _ = vals
        name = buf[off + 110:off + 110 + namesize - 1].decode("utf-8", "surrogateescape")
        data_off = (off + 110 + namesize + 3) & ~3
        next_off = (data_off + filesize + 3) & ~3
        if name == "TRAILER!!!":
            break
        entries.append({
            "ino": ino, "mode": mode, "uid": uid, "gid": gid,
            "nlink": nlink, "mtime": mtime,
            "devmaj": devmaj, "devmin": devmin, "rdevmaj": rdevmaj, "rdevmin": rdevmin,
            "name": name, "data": buf[data_off:data_off + filesize],
        })
        off = next_off
    return entries


def pack_cpio(entries):
    out = bytearray()
    next_ino = 300000
    for e in entries:
        name_b = e["name"].encode("utf-8", "surrogateescape") + b"\x00"
        data_b = e["data"]
        ino = e.get("ino") or next_ino
        next_ino += 1
        hdr = (
            "070701"
            f"{ino:08X}{e['mode']:08X}{e['uid']:08X}{e['gid']:08X}"
            f"{e.get('nlink', 1):08X}{e.get('mtime', 0):08X}{len(data_b):08X}"
            f"{e.get('devmaj', 0):08X}{e.get('devmin', 0):08X}"
            f"{e.get('rdevmaj', 0):08X}{e.get('rdevmin', 0):08X}"
            f"{len(name_b):08X}00000000"
        ).encode("ascii")
        out.extend(hdr)
        out.extend(name_b)
        while len(out) % 4:
            out.append(0)
        out.extend(data_b)
        while len(out) % 4:
            out.append(0)
    tname = b"TRAILER!!!\x00"
    thdr = ("070701" + "0" * 24 + "00000000" + "00000001" + "0" * 48 + f"{len(tname):08X}00000000").encode("ascii")
    out.extend(thdr)
    out.extend(tname)
    while len(out) % 4:
        out.append(0)
    while len(out) % 512:
        out.append(0)
    return bytes(out)


def unpack_ramdisk(img_path: pathlib.Path, work: pathlib.Path, tag: str) -> bytes:
    raw = img_path.read_bytes()
    magic, ksize, rsize, _, _ = struct.unpack_from("<8sIIII", raw, 0)
    assert magic == b"ANDROID!" and ksize == 0, f"{img_path} is not a boot v4 ramdisk-only recovery image"
    comp = work / f"{tag}.lz4"
    cpio = work / f"{tag}.cpio"
    comp.write_bytes(raw[4096:4096 + rsize])
    subprocess.check_call(["lz4", "-df", str(comp), str(cpio)])
    return cpio.read_bytes()


def disable_phoenix_recovery(rc_bytes: bytes) -> bytes:
    lines = rc_bytes.decode("utf-8", "surrogateescape").splitlines(keepends=True)
    out_lines = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip() == "start phoenix_recovery":
            out_lines.append("# " + line)
            i += 1
            continue
        out_lines.append(line)
        if line.startswith("service phoenix_recovery "):
            i += 1
            sec = []
            has_dis = False
            while i < len(lines) and (lines[i].startswith(" ") or lines[i].startswith("\t")):
                if lines[i].strip() == "disabled":
                    has_dis = True
                sec.append(lines[i])
                i += 1
            if not has_dis:
                out_lines.append("    disabled\n")
            out_lines.extend(sec)
            continue
        i += 1
    return "".join(out_lines).encode("utf-8", "surrogateescape")


def main():
    ap = argparse.ArgumentParser(description="Repack Skyward Recovery onto stock OnePlus Ace 7 (PYF110) recovery.img")
    ap.add_argument("--stock", required=True, type=pathlib.Path, help="Stock OnePlus Ace 7 (PYF110) recovery.img")
    ap.add_argument("--skyward-img", required=True, type=pathlib.Path, help="Prebuilt Skyward ossi recovery.img to extract Skyward assets from")
    ap.add_argument("--device-toml", type=pathlib.Path, help="Optional devices/ossi.toml override")
    ap.add_argument("--patch-pyf110-adbd", action="store_true", help="Patch PYF110 user-build adbd (0xa0598/0xa0744) for root/no-auth ADB")
    ap.add_argument("--out", required=True, type=pathlib.Path, help="Output vbmetafixed recovery.img path")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as td:
        work = pathlib.Path(td)
        sw_entries = {e["name"]: e for e in parse_cpio(unpack_ramdisk(args.skyward_img, work, "skyward"))}
        pyf_list = parse_cpio(unpack_ramdisk(args.stock, work, "stock"))
        pyf_idx = {e["name"]: i for i, e in enumerate(pyf_list)}

        def upsert(name, mode, data, nlink=1):
            entry = {
                "ino": 0, "mode": mode, "uid": 0, "gid": 0,
                "nlink": nlink, "mtime": 0,
                "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
                "name": name, "data": data,
            }
            if name in pyf_idx:
                entry["ino"] = pyf_list[pyf_idx[name]]["ino"]
                pyf_list[pyf_idx[name]] = entry
            else:
                pyf_idx[name] = len(pyf_list)
                pyf_list.append(entry)

        upsert("system/bin/recovery", 0o100755, sw_entries["system/bin/recovery"]["data"])
        for cmd in ["unzip", "7za", "avbctl", "resetprop", "zstd"]:
            upsert(f"system/bin/{cmd}", 0o120755, b"recovery")

        upsert("skyward", 0o040755, b"", nlink=2)
        upsert("skyward/system-init", 0o100755, sw_entries["skyward/system-init"]["data"])
        if args.device_toml:
            dev_toml_bytes = args.device_toml.read_bytes()
        else:
            dev_toml_bytes = (
                sw_entries["skyward/device.toml"]["data"]
                .decode("utf-8")
                .replace('model = "OnePlus Ace 7 Pro"', 'model = "OnePlus Ace 7"')
                .encode("utf-8")
            )
        upsert("skyward/device.toml", 0o100644, dev_toml_bytes)
        for asset in ["skyward/MiSansVF.ttf", "skyward/KirkMono-Regular.ttf", "skyward/KirkMono-OFL.txt"]:
            upsert(asset, 0o100644, sw_entries[asset]["data"])

        if "system/etc/task_profiles.json" not in pyf_idx:
            upsert("system/etc/task_profiles.json", 0o100644, sw_entries["system/etc/task_profiles.json"]["data"])
        upsert("system/etc/init/skyward-mtp.rc", 0o100644, sw_entries["system/etc/init/skyward-mtp.rc"]["data"])
        if "system/bin/bootstrap" not in pyf_idx:
            upsert("system/bin/bootstrap", 0o040755, b"", nlink=2)
        if "system/bin/bootstrap/linker64" not in pyf_idx:
            upsert("system/bin/bootstrap/linker64", 0o120755, b"/system/bin/linker64")

        strip_keys = {b"ro.build.version.release", b"ro.build.version.security_patch", b"ro.vendor.build.security_patch"}
        new_props = [
            line for line in pyf_list[pyf_idx["prop.default"]]["data"].splitlines(keepends=True)
            if line.split(b"=", 1)[0] not in strip_keys
        ]
        new_props.append(b"\nro.secure=0\nro.adb.secure=0\nro.debuggable=1\nro.ota.allow_downgrade=true\nsys.usb.config_disable=0\n")
        pyf_list[pyf_idx["prop.default"]]["data"] = b"".join(new_props)

        pyf_list[pyf_idx["system/etc/init/hw/init.rc"]]["data"] = disable_phoenix_recovery(
            pyf_list[pyf_idx["system/etc/init/hw/init.rc"]]["data"]
        )

        if args.patch_pyf110_adbd:
            adbd = bytearray(pyf_list[pyf_idx["system/bin/adbd"]]["data"])
            if struct.unpack_from("<I", adbd, 0xa0598)[0] == 0x34000040 and struct.unpack_from("<I", adbd, 0xa0744)[0] == 0x36000a08:
                struct.pack_into("<I", adbd, 0xa0598, 0xd503201f)  # nop (auth_required = false)
                struct.pack_into("<I", adbd, 0xa0744, 0x14000050)  # b 0xa0884 (stay uid=0)
                pyf_list[pyf_idx["system/bin/adbd"]]["data"] = bytes(adbd)
            else:
                print("WARNING: adbd binary offsets did not match PYF110_17.0.0.154; skipping adbd binary patch.")

        cpio_out = work / "out.cpio"
        lz4_out = work / "out.lz4"
        cpio_out.write_bytes(pack_cpio(pyf_list))
        subprocess.check_call(["lz4", "-l", "-9", "-f", str(cpio_out), str(lz4_out)])
        subprocess.check_call(["lz4", "-t", str(lz4_out)])
        new_rd = lz4_out.read_bytes()

        stock = args.stock.read_bytes()
        part_size = len(stock)
        stock_avbf = stock[-64:]
        assert stock_avbf[:4] == b"AVBf"
        stock_vo = struct.unpack_from(">Q", stock_avbf, 20)[0]
        stock_vs = struct.unpack_from(">Q", stock_avbf, 28)[0]
        stock_vbmeta = stock[stock_vo:stock_vo + stock_vs]
        assert stock_vbmeta[:4] == b"AVB0"

        boot_hdr = bytearray(stock[:4096])
        struct.pack_into("<I", boot_hdr, 12, len(new_rd))
        img_len = ((4096 + len(new_rd)) + 4095) & ~4095
        assert img_len + stock_vs + 4096 <= part_size, "Repacked image exceeds recovery partition size!"

        out = bytearray(part_size)
        out[:4096] = boot_hdr
        out[4096:4096 + len(new_rd)] = new_rd
        out[img_len:img_len + stock_vs] = stock_vbmeta
        footer = bytearray(64)
        footer[0:4] = b"AVBf"
        struct.pack_into(">IIQQQ", footer, 4, 1, 0, img_len, img_len, stock_vs)
        out[part_size - 64:] = footer

        args.out.write_bytes(out)
        print(f"Wrote {args.out} ({len(out)} bytes), SHA256={hashlib.sha256(out).hexdigest()}")


if __name__ == "__main__":
    main()
