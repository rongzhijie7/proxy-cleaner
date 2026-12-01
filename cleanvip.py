
import copy
import gzip
import os
import random
import re
import shutil
import subprocess
import time
from collections import defaultdict
from urllib.parse import quote

import requests
import yaml


# ============================================================
# 1. 基本配置
# ============================================================

SOURCE_URL = (
    "https://gist.githubusercontent.com/"
    "rongzhijie7/76ce5d8efc7e0f92cda3b59a82536532/raw/VIP"
)

OUTPUT_FILE = "cleanvip.yaml"

# YouTube 连通性测速
TEST_URL = "https://www.youtube.com/generate_204"
TEST_TIMEOUT = 5000

# Mihomo 测速环境
MIHOMO_API = "http://127.0.0.1:9090"
MIHOMO_DIR = ".mihomo_test"
MIHOMO_BIN = "./mihomo"

# 每个前缀、每个地区保留数量
MAX_NODES_PER_REGION = 2


# ============================================================
# 2. 地区配置
# ============================================================

REGIONS = {
    "HK": {
        "name": "香港",
        "flag": "🇭🇰",
        "aliases": ["香港", "Hong Kong", "HongKong", "HK"],
    },
    "TW": {
        "name": "台湾",
        "flag": "🇼🇸",
        "aliases": ["台湾", "臺灣", "Taiwan", "TW"],
    },
    "SG": {
        "name": "狮城",
        "flag": "🇸🇬",
        "aliases": ["新加坡", "狮城", "獅城", "Singapore", "SG"],
    },
    "JP": {
        "name": "日本",
        "flag": "🇯🇵",
        "aliases": ["日本", "Japan", "JP"],
    },
    "US": {
        "name": "美国",
        "flag": "🇺🇸",
        "aliases": ["美国", "美國", "United States", "USA", "US"],
    },
}

# 前缀顺序
PREFIXES = ["NW", "PR", "IF"]

# 需要测速的前缀
SPEED_TEST_PREFIXES = ["NW", "IF"]

# 不测速、随机抽取的前缀
RANDOM_PREFIXES = ["PR"]


# ============================================================
# 3. HTTP 请求
# ============================================================

SESSION = requests.Session()

SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 CleanVIP-Node-Filter"
})


def http_get(url, **kwargs):
    response = SESSION.get(url, **kwargs)
    response.raise_for_status()
    return response


# ============================================================
# 4. 地区识别
# ============================================================

def contains_region_code(name, code):
    """
    两位地区代码按独立单词识别，
    避免误匹配其他英文单词。
    """
    return bool(
        re.search(
            rf"(?<![A-Z0-9]){re.escape(code)}(?![A-Z0-9])",
            name.upper()
        )
    )


def get_region(node_name):
    name = str(node_name)
    lower_name = name.lower()

    for code, info in REGIONS.items():
        for alias in sorted(
            info["aliases"],
            key=len,
            reverse=True
        ):
            if (
                alias.isascii()
                and alias.isalpha()
                and len(alias) <= 2
            ):
                if contains_region_code(name, alias):
                    return code

            elif alias.lower() in lower_name:
                return code

    return None


# ============================================================
# 5. 前缀识别
# ============================================================

def get_prefix(node_name):
    """
    根据原始节点名称识别 NW、PR、IF。

    同时包含多个前缀的节点跳过，
    防止一个节点被重复归类。
    """
    name = str(node_name).upper()

    matched = [
        prefix
        for prefix in PREFIXES
        if prefix in name
    ]

    if len(matched) == 1:
        return matched[0]

    if len(matched) > 1:
        print(f"[跳过] 节点包含多个前缀：{node_name}")

    return None


# ============================================================
# 6. 按地区和前缀筛选
# ============================================================

def filter_nodes(raw_nodes):
    candidates = defaultdict(list)

    for node in raw_nodes:
        if not isinstance(node, dict):
            continue

        node_name = node.get("name")

        if not node_name:
            continue

        region = get_region(node_name)
        prefix = get_prefix(node_name)

        if region is None:
            print(f"[跳过] 未识别地区：{node_name}")
            continue

        if prefix is None:
            print(f"[跳过] 未识别前缀：{node_name}")
            continue

        candidates[(prefix, region)].append(node)

    print("\n========== 原始筛选统计 ==========")

    for prefix in PREFIXES:
        for region, info in REGIONS.items():
            count = len(candidates[(prefix, region)])

            print(
                f"{prefix} / {region}{info['name']}: "
                f"{count} 条"
            )

    return candidates


# ============================================================
# 7. 下载最新 Mihomo
# ============================================================

def download_mihomo():
    api_url = (
        "https://api.github.com/repos/"
        "MetaCubeX/mihomo/releases/latest"
    )

    print("\n[信息] 正在查询 Mihomo 最新版本")

    release = http_get(
        api_url,
        timeout=30
    ).json()

    assets = release.get("assets", [])

    candidates = [
        asset for asset in assets
        if "linux-amd64-v3" in asset["name"]
        and asset["name"].endswith(".gz")
    ]

    if not candidates:
        candidates = [
            asset for asset in assets
            if "linux-amd64" in asset["name"]
            and "v3" not in asset["name"]
            and asset["name"].endswith(".gz")
        ]

    if not candidates:
        raise RuntimeError(
            "没有找到适用于 Linux amd64 的 Mihomo 压缩包"
        )

    asset = candidates[0]

    print(
        f"[信息] Mihomo 版本："
        f"{release.get('tag_name', 'unknown')}"
    )

    print(f"[信息] 下载文件：{asset['name']}")

    response = http_get(
        asset["browser_download_url"],
        timeout=120
    )

    compressed_file = "mihomo.gz"

    with open(compressed_file, "wb") as f:
        f.write(response.content)

    with gzip.open(compressed_file, "rb") as src:
        with open(MIHOMO_BIN, "wb") as dst:
            shutil.copyfileobj(src, dst)

    os.remove(compressed_file)

    os.chmod(MIHOMO_BIN, 0o755)

    result = subprocess.run(
        [MIHOMO_BIN, "-v"],
        capture_output=True,
        text=True,
        timeout=15
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Mihomo 二进制文件验证失败："
            + result.stderr
        )

    print("[信息] Mihomo 下载并验证成功")
    print(result.stdout.strip())


# ============================================================
# 8. 启动 Mihomo 测速环境
# ============================================================

def start_mihomo(test_nodes):
    if os.path.exists(MIHOMO_DIR):
        shutil.rmtree(MIHOMO_DIR)

    os.makedirs(MIHOMO_DIR)

    proxies = []

    for index, item in enumerate(test_nodes, start=1):
        proxy = copy.deepcopy(item["node"])

        # 临时唯一名称，避免原始名称重复
        proxy["name"] = f"VIP_TEST_{index:04d}"

        item["test_name"] = proxy["name"]

        proxies.append(proxy)

    config = {
        "mixed-port": 7890,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "external-controller": "127.0.0.1:9090",
        "proxies": proxies,
        "proxy-groups": [
            {
                "name": "TEST",
                "type": "select",
                "proxies": [
                    proxy["name"]
                    for proxy in proxies
                ],
            }
        ],
        "rules": [
            "MATCH,TEST"
        ],
    }

    config_file = os.path.join(
        MIHOMO_DIR,
        "config.yaml"
    )

    with open(
        config_file,
        "w",
        encoding="utf-8"
    ) as f:
        yaml.safe_dump(
            config,
            f,
            allow_unicode=True,
            sort_keys=False
        )

    log_file = open(
        os.path.join(MIHOMO_DIR, "mihomo.log"),
        "w",
        encoding="utf-8"
    )

    process = subprocess.Popen(
        [
            os.path.abspath(MIHOMO_BIN),
            "-d",
            os.path.abspath(MIHOMO_DIR),
            "-f",
            os.path.abspath(config_file),
        ],
        stdout=log_file,
        stderr=subprocess.STDOUT
    )

    for _ in range(30):
        if process.poll() is not None:
            log_file.close()

            with open(
                os.path.join(MIHOMO_DIR, "mihomo.log"),
                encoding="utf-8"
            ) as f:
                error_log = f.read()

            raise RuntimeError(
                "Mihomo 启动失败：\n" + error_log[-4000:]
            )

        try:
            response = requests.get(
                MIHOMO_API,
                timeout=2
            )

            if response.status_code == 200:
                print("[信息] Mihomo 测速环境启动成功")
                return process, log_file

        except requests.RequestException:
            pass

        time.sleep(1)

    process.terminate()
    log_file.close()

    raise RuntimeError(
        "等待 Mihomo 控制接口启动超时"
    )


# ============================================================
# 9. 单节点测速
# ============================================================

def test_node(node_name):
    encoded_name = quote(
        node_name,
        safe=""
    )

    url = (
        f"{MIHOMO_API}/proxies/{encoded_name}/delay"
        f"?url={quote(TEST_URL, safe='')}"
        f"&timeout={TEST_TIMEOUT}"
    )

    try:
        response = requests.get(
            url,
            timeout=12
        )

        if response.status_code != 200:
            return None

        data = response.json()
        delay = data.get("delay")

        if isinstance(delay, (int, float)) and delay > 0:
            return int(delay)

    except (
        requests.RequestException,
        ValueError,
        TypeError
    ):
        pass

    return None


# ============================================================
# 10. 只对 NW、IF 节点测速
# ============================================================

def test_nodes(candidates):
    test_list = []

    for prefix in SPEED_TEST_PREFIXES:
        for region in REGIONS:
            for node in candidates[(prefix, region)]:
                test_list.append({
                    "node": node,
                    "prefix": prefix,
                    "region": region,
                    "delay": None,
                    "test_name": None,
                })

    if not test_list:
        print("\n[信息] 没有 NW 或 IF 节点需要测速")
        return []

    print(
        f"\n[信息] NW、IF 待测速节点总数："
        f"{len(test_list)}"
    )

    download_mihomo()

    process = None
    log_file = None

    try:
        process, log_file = start_mihomo(test_list)

        for index, item in enumerate(test_list, start=1):
            original_name = item["node"]["name"]
            test_name = item["test_name"]

            delay = test_node(test_name)

            item["delay"] = delay

            if delay is not None:
                print(
                    f"[测速成功] {index}/{len(test_list)} "
                    f"{original_name} "
                    f"{delay} ms"
                )
            else:
                print(
                    f"[测速失败] {index}/{len(test_list)} "
                    f"{original_name}"
                )

    finally:
        if process is not None:
            process.terminate()

            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

        if log_file is not None:
            log_file.close()

    return test_list


# ============================================================
# 11. NW、IF 按测速结果选择最快两条
# ============================================================

def select_speed_nodes(tested_nodes):
    selected = defaultdict(list)

    for item in tested_nodes:
        if item["delay"] is None:
            continue

        key = (
            item["prefix"],
            item["region"]
        )

        selected[key].append(item)

    result = []

    print("\n========== NW、IF 测速筛选结果 ==========")

    for prefix in SPEED_TEST_PREFIXES:
        for region, info in REGIONS.items():
            key = (prefix, region)

            nodes = selected[key]

            # 延迟从低到高排序
            nodes.sort(
                key=lambda item: item["delay"]
            )

            # 每个地区最多保留两条
            nodes = nodes[:MAX_NODES_PER_REGION]

            print(
                f"\n{prefix} / {region}{info['name']}"
            )

            if not nodes:
                print("  无测速成功节点")
                continue

            for index, item in enumerate(
                nodes,
                start=1
            ):
                print(
                    f"  {index}. "
                    f"{item['node']['name']} "
                    f"{item['delay']} ms"
                )

                result.append(item)

    return result


# ============================================================
# 12. PR 节点随机抽取两条，不测速
# ============================================================

def select_random_nodes(candidates):
    """
    PR 节点不执行任何测速。

    每个地区从原始候选节点中随机抽取最多两条。
    不检查节点延迟，也不检查实际连通性。
    """
    result = []

    print("\n========== PR 随机筛选结果 ==========")

    for region, info in REGIONS.items():
        nodes = candidates[("PR", region)]

        if not nodes:
            print(
                f"\nPR / {region}{info['name']}: "
                "没有候选节点"
            )
            continue

        count = min(
            MAX_NODES_PER_REGION,
            len(nodes)
        )

        # 随机抽取，不进行测速
        chosen = random.sample(
            nodes,
            count
        )

        print(
            f"\nPR / {region}{info['name']}: "
            f"随机抽取 {count} 条"
        )

        for index, node in enumerate(
            chosen,
            start=1
        ):
            print(
                f"  {index}. {node['name']}"
            )

            result.append({
                "node": node,
                "prefix": "PR",
                "region": region,
            })

    return result


# ============================================================
# 13. 合并三类筛选结果
# ============================================================

def combine_selected_nodes(speed_nodes, random_nodes):
    """
    最终顺序：
    NW -> PR -> IF

    每个前缀内部按地区顺序：
    HK -> TW -> SG -> JP -> US
    """
    all_nodes = speed_nodes + random_nodes

    prefix_order = {
        prefix: index
        for index, prefix in enumerate(PREFIXES)
    }

    region_order = {
        region: index
        for index, region in enumerate(REGIONS)
    }

    all_nodes.sort(
        key=lambda item: (
            prefix_order[item["prefix"]],
            region_order[item["region"]],
            item.get("delay", 0)
            if item["prefix"] != "PR"
            else 0
        )
    )

    return all_nodes


# ============================================================
# 14. 最终节点命名
# ============================================================

def rename_nodes(selected_nodes):
    """
    命名格式：

    国旗 + 地区代码 + 地区名称 + 前缀 + 两位序号

    示例：

    🇭🇰HK香港NW01
    🇼🇸TW台湾NW01
    🇸🇬SG狮城PR01
    🇯🇵JP日本IF01
    🇺🇸US美国IF01

    每个前缀、每个地区独立编号。
    """

    result = []

    counters = defaultdict(int)

    for item in selected_nodes:
        prefix = item["prefix"]
        region = item["region"]

        counters[(prefix, region)] += 1

        number = counters[(prefix, region)]

        info = REGIONS[region]

        final_name = (
            f"{info['flag']}"
            f"{region}"
            f"{info['name']}"
            f"{prefix}"
            f"{number:02d}"
        )

        node = copy.deepcopy(item["node"])
        node["name"] = final_name

        result.append(node)

    names = [
        node["name"]
        for node in result
    ]

    if len(names) != len(set(names)):
        raise RuntimeError(
            "最终节点名称发生重复，停止生成配置"
        )

    return result


# ============================================================
# 15. 保存输出
# ============================================================

def save_output(nodes):
    """
    没有有效节点时，不覆盖旧文件。
    """
    if not nodes:
        raise RuntimeError(
            "最终没有可用节点，保留原有输出文件"
        )

    output = {
        "proxies": nodes
    }

    temp_file = OUTPUT_FILE + ".tmp"

    with open(
        temp_file,
        "w",
        encoding="utf-8"
    ) as f:
        yaml.safe_dump(
            output,
            f,
            allow_unicode=True,
            sort_keys=False
        )

    os.replace(
        temp_file,
        OUTPUT_FILE
    )

    print(
        f"\n[成功] 已生成 {OUTPUT_FILE}"
    )

    print(
        f"[成功] 最终保留 {len(nodes)} 条节点"
    )


# ============================================================
# 16. 主程序
# ============================================================

def main():
    print("====================================")
    print("       CleanVIP 节点筛选程序")
    print("====================================")

    print(f"[信息] 节点源：{SOURCE_URL}")
    print(f"[信息] 测速地址：{TEST_URL}")

    # 第一步：下载节点源
    print("\n[步骤 1] 下载节点源")

    response = http_get(
        SOURCE_URL,
        timeout=60
    )

    raw_data = yaml.safe_load(
        response.text
    )

    if not isinstance(raw_data, dict):
        raise RuntimeError(
            "节点源 YAML 格式不正确"
        )

    raw_nodes = raw_data.get("proxies", [])

    if not isinstance(raw_nodes, list):
        raise RuntimeError(
            "节点源中没有有效的 proxies 列表"
        )

    if not raw_nodes:
        raise RuntimeError(
            "节点源没有任何节点，停止运行"
        )

    print(
        f"[信息] 原始节点数量：{len(raw_nodes)}"
    )

    # 第二步：按地区和前缀筛选
    print("\n[步骤 2] 按地区和前缀筛选")

    candidates = filter_nodes(raw_nodes)

    # 第三步：NW、IF 测速
    print("\n[步骤 3] NW、IF 使用 YouTube 测速")

    tested_nodes = test_nodes(candidates)

    speed_nodes = select_speed_nodes(tested_nodes)

    # 第四步：PR 随机抽取，不测速
    print("\n[步骤 4] PR 随机抽取，不执行测速")

    random_nodes = select_random_nodes(candidates)

    # 第五步：合并结果
    print("\n[步骤 5] 合并筛选结果")

    selected_nodes = combine_selected_nodes(
        speed_nodes,
        random_nodes
    )

    # 第六步：重新命名
    print("\n[步骤 6] 重新命名节点")

    final_nodes = rename_nodes(selected_nodes)

    # 第七步：生成配置
    print("\n[步骤 7] 生成配置")

    save_output(final_nodes)

    print("\n====================================")
    print("             处理完成")
    print("====================================")


if __name__ == "__main__":
    try:
        main()

    except Exception as error:
        print(
            f"\n[错误] 程序运行失败：{error}"
        )
        raise
