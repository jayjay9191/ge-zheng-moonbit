# GridProof Raster Diff

比较共享坐标网格上的两张分类栅格。返回 4 × 4 混淆矩阵、差异总数、首个差异行列以及比较和跳过的像元数。基线和结果的数量恰好相同也能发现错位。

`compare_cells` 接收两组同宽同高的行优先数组。类别依次为 -2（NoData）、-1（下降）、0（稳定）、1（上升）。矩阵行代表基线，列代表结果。坐标从零开始。默认比较 NoData，`omit_reference_nodata=true` 只跳过基线的 NoData，结果意外变为 NoData 仍会报告。先在调用侧核对坐标系、原点和像元大小。

```sh
moon test --target native
moon test --target js
moon test --target wasm-gc
moon run example
```

示例交换两个同面积的分类，输出 2 处不一致和首个坐标 `(0, 1)`。
