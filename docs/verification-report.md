# 格证四地验证报告

两期 Landsat Collection 2 Level-2 的红光、近红外和 QA 波段按原始清单核验 SHA-256。ArcGIS Pro Spatial Analyst 通过 Map Algebra 生成分类基线，使用 `Con` 输出增、减、稳定或排除，使用 `BitwiseAnd` 读取 `QA_PIXEL` 和 `QA_RADSAT`。每地的两张 128 × 128 分类图使用相同 0.15 阈值，分别运行直接计算与 QA 筛选。直接模式仍排除无数据和无法计算 NDVI 的像元。

| 样区与影像日期 | 基线工具 | 直接一致 | QA 筛选一致 | 不一致 |
| --- | --- | ---: | ---: | ---: |
| [巢湖](chaohu-arcgis.json)，2024-04-18、10-11 | ArcGIS Pro 3.7.1 Spatial Analyst | 16,384 | 16,384 | 0 |
| [肥东](feidong-arcgis.json)，2024-09-09、09-25 | ArcGIS Pro 3.7.1 Spatial Analyst | 16,384 | 16,384 | 0 |
| [南京](nanjing-arcgis.json)，2024-05-13、10-04 | ArcGIS Pro 3.7.1 Spatial Analyst | 16,384 | 16,384 | 0 |
| [杭州](hangzhou-arcgis.json)，2024-05-14、11-06 | ArcGIS Pro 3.7.1 Spatial Analyst | 16,384 | 16,384 | 0 |
| **合计** | | **65,536** | **65,536** | **0** |

**一致率 131,072 / 131,072 = 100%。** 排除像元也有独立类别，并参与逐像元对照。统计范围是四个样区、两种 QA 模式、同一阈值。

干净源码目录运行 `python scripts/verify_local.py`，由脚本构建 CLI 并执行对照。已解压离线验收包或已有 `gezheng.js` 时运行下方命令即可。复跑需要 Node.js 24 和 Python 3.10+，从源码构建还需 MoonBit 1.0.0-rc1 或更新版。

```sh
python scripts/verify_arcgis_baselines.py --cli gezheng.js
```

脚本核对输入摘要、影像 ID、栅格原点、EPSG 与分类摘要，再逐个比较像元。遇到差异会给出总数和第一个像元的行列，同时核对增损面积等统计。最后一行应为 `PASS 131,072 archived ArcGIS pixel classifications`。

重新生成基线需要 ArcGIS Pro 和 Spatial Analyst。在 ArcGIS Pro 的 Python 环境运行 `python scripts/verify_arcgis.py --site hangzhou --spatial-analyst`，也可把 `hangzhou` 换成 `chaohu`、`feidong` 或 `nanjing`。

[基线复跑代码](../scripts/verify_arcgis_baselines.py) · [基线生成代码](../scripts/verify_arcgis.py) · [GitHub Actions](https://github.com/jayjay9191/ge-zheng-moonbit/actions/workflows/verify.yml)