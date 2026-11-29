---
layout: default
title: LPP on Thin Rectangles
math: true
---

## Main Result
Let vertex weights $$(w_{ij})_{i,j \geq 1}$$ be i.i.d. with mean $$\mu,$$ variance $$\sigma^2 > 0$$, and all moments finite. Let $$L(N,k)$$ be the largest sum of vertex weights along an up-right path from $$(1,1)$$ to $$(N,K)$$ (including the endpoints). Fix $$0 < a < 3/5$$ and write

$$
\begin{aligned}
k &= \lfloor N^a\rfloor, & T &= N+k-1, \\
\lambda &= T/k, & d &= \sqrt N\,k^{-1/6}.
\end{aligned}
$$

If $\xi$ has the GUE Tracy–Widom law, then
$$
\boxed{\frac{L(N,k)-\mathbb E L(N,k)}{\sigma d}
       \ \Longrightarrow\ \xi-\mathbb E\xi.}
\tag{T}
$$


## Remarks on the Production of the Result

