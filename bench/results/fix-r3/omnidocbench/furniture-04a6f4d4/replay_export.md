---
title: "furniture-04a6f4d4"
lang: "pl"
---
# page.png

## Spis treści

    - [G.1.3. BOUNDS ON THE SECOND MOMENT ALONG THE FINITE-PARTICLE SYSTEMS](#flow-0) — str. 1

### G.1.3. BOUNDS ON THE SECOND MOMENT ALONG THE FINITE-PARTICLE SYSTEMS

In this section, we show that along the finite-particle dynamics (16) and algorithm (20), the distributions remain in $\mathcal{P}(\mathbb{R}^{2dN})$.

Under Assumption 1, recall from Theorem 35 (in Section H) that there exists a unique equilibrium point $z^\* = (x^\*, y^\*) \in \mathbb{R}^{2d}$ which satisfies $\nabla V(z^\*) = 0$. Define $\mathbf{z}^\* = (x^\*, \dots, x^\*, y^\*, \dots, y^\*) \in \mathbb{R}^{2dN}$. Then by construction, $b^{\mathbf{Z}}(\mathbf{z}^\*) = 0$, where $b^{\mathbf{Z}}$ is the vector field defined in (17).

**Lemma 31** *Assume Assumption 1. Suppose $\mathbf{Z}\_t \sim \rho\_t^{\mathbf{Z}}$ evolves following the finite-particle dynamics (16) in $\mathbb{R}^{2dN}$ from $\mathbf{Z}\_0 \sim \rho\_0^{\mathbf{Z}} \in \mathcal{P}(\mathbb{R}^{2dN})$. Then $\rho\_t^{\mathbf{Z}} \in \mathcal{P}(\mathbb{R}^{2dN})$ for all $t \geq 0$.*

**Proof** We note that $\rho\_t^{\mathbf{Z}}$ is absolutely continuous with respect to the Lebesgue measure on $\mathbb{R}^{2dN}$ by virtue of the Brownian motion component in the dynamics (16). We now show that the second moment of $\rho\_t^{\mathbf{Z}}$ remains finite for all $t \geq 0$. Since $\mathbf{Z}\_t$ evolves following the dynamics (16), its density $\rho\_t^{\mathbf{Z}}$ evolves following the Fokker-Planck equation:

$$
\frac{\partial \rho_t^{\mathbf{Z}}}{\partial t} = -\nabla \cdot (\rho_t^{\mathbf{Z}} b^{\mathbf{Z}}) + \tau \Delta \rho_t^{\mathbf{Z}}.
$$

From this, we can compute, using integration by parts:

$$
\begin{aligned} \frac{d}{dt} \mathbb{E}_{\rho_t^{\mathbf{Z}}} [\|\mathbf{Z}_t - \mathbf{z}^*\|^2] &= \int_{\mathbb{R}^{2dN}} \frac{\partial \rho_t^{\mathbf{Z}}(\mathbf{z})}{\partial t} \|\mathbf{z} - \mathbf{z}^*\|^2 d\mathbf{z} \\ &= \int_{\mathbb{R}^{2dN}} (-\nabla \cdot (\rho_t^{\mathbf{Z}} b^{\mathbf{Z}})(\mathbf{z}) + \tau \Delta \rho_t^{\mathbf{Z}}(\mathbf{z})) \|\mathbf{z} - \mathbf{z}^*\|^2 d\mathbf{z} \\ &= \int_{\mathbb{R}^{2dN}} \rho_t^{\mathbf{Z}}(\mathbf{z}) \langle b^{\mathbf{Z}}(\mathbf{z}), \nabla (\|\mathbf{z} - \mathbf{z}^*\|^2) \rangle d\mathbf{z} + \tau \int_{\mathbb{R}^{2dN}} \rho_t^{\mathbf{Z}}(\mathbf{z}) \Delta (\|\mathbf{z} - \mathbf{z}^*\|^2) d\mathbf{z} \\ &= 2 \int_{\mathbb{R}^{2dN}} \rho_t^{\mathbf{Z}}(\mathbf{z}) \langle b^{\mathbf{Z}}(\mathbf{z}), \mathbf{z} - \mathbf{z}^* \rangle d\mathbf{z} + \tau \int_{\mathbb{R}^{2dN}} \rho_t^{\mathbf{Z}}(\mathbf{z}) (4dN) d\mathbf{z} \\ &= 2 \int_{\mathbb{R}^{2dN}} \rho_t^{\mathbf{Z}}(\mathbf{z}) \langle b^{\mathbf{Z}}(\mathbf{z}) - b^{\mathbf{Z}}(\mathbf{z}^*), \mathbf{z} - \mathbf{z}^* \rangle d\mathbf{z} + 4\tau dN \\ &\leq -2\alpha \int_{\mathbb{R}^{2dN}} \rho_t^{\mathbf{Z}}(\mathbf{z}) \|\mathbf{z} - \mathbf{z}^*\|^2 d\mathbf{z} + 4\tau dN \\ &= -2\alpha \mathbb{E}_{\rho_t^{\mathbf{Z}}} [\|\mathbf{Z}_t - \mathbf{z}^*\|^2] + 4\tau dN \end{aligned}
$$

where the inequality above uses the property that $-b^{\mathbf{Z}}$ is $\alpha$-strongly monotone, from Lemma 12. We can write the differential inequality above equivalently as:

$$
\frac{d}{dt} \left( e^{2\alpha t} \mathbb{E}_{\rho_t^{\mathbf{Z}}} [\|\mathbf{Z}_t - \mathbf{z}^*\|^2] \right) \leq e^{2\alpha t} 4\tau dN.
$$

Integrating from 0 to $t$ and rearranging the result gives:

$$
\begin{aligned} \mathbb{E}_{\rho_t^{\mathbf{Z}}} [\|\mathbf{Z}_t - \mathbf{z}^*\|^2] &\leq e^{-2\alpha t} \mathbb{E}_{\rho_0^{\mathbf{Z}}} [\|\mathbf{Z}_0 - \mathbf{z}^*\|^2] + \frac{(1 - e^{-2\alpha t})}{\alpha} 2\tau dN \\ &\leq \mathbb{E}_{\rho_0^{\mathbf{Z}}} [\|\mathbf{Z}_0 - \mathbf{z}^*\|^2] + \frac{2\tau dN}{\alpha}. \end{aligned}
$$
