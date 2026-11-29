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
\frac{L(N,k)-\mathbb E L(N,k)}{\sigma d}
       \ \Longrightarrow\ \xi-\mathbb E\xi.
$$

Write $F$ for the law of $X=(w-\mu)/\sigma$, $\kappa=\mathbb EX^3$, and take
$$
p=\frac12\left(1-\frac{\kappa}{\sqrt{4+\kappa^2}}\right),\quad
s_p=\sqrt{p(1-p)},\quad Q=\operatorname{Law}((B-p)/s_p),\quad B\sim{\rm Bernoulli}(p).
$$
These laws match in their first three moments, since the standardized Bernoulli skewness is $(1-2p)/s_p$. For $A=F,Q$, let $Z_l^A$ be the difference of two independent sums of $l$ entries of law $A$. Define
$$
c=\frac12\sum_{l\ge1}\frac{\mathbb E|Z_l^F|-\mathbb E|Z_l^Q|}{l},\qquad
C_Q=2\sqrt{Tk}-(p/s_p)k,\qquad C_N=\mu T+\sigma[C_Q+(k-1)c].
$$
The proof shows absolute convergence of the series, $(L-C_N)/(\sigma d)\Rightarrow\xi$, and $\mathbb EL=C_N+\sigma d\,\mathbb E\xi+o(\sigma d)$ throughout $0<a<3/5$.


## Remarks on the Production of the Result

