---
title: "lists-06bec611"
lang: "pl"
---
# page.png

## Spis treści

  - [4 Numerical result](#flow-0) — str. 1

## 4 Numerical result

In this section, we undertake a numerical verification of the asymptotic normality for the initial Bayes estimator $\hat{\mu}\_{n,\varepsilon}^{(0)}$ and the adaptive Bayes estimators $\hat{\sigma}\_{n,\varepsilon}$, $\hat{\mu}\_{n,\varepsilon}$ and $\hat{\alpha}\_\lambda$ in Theorem 3.1 of Section 3. Firstly, I will describe the setting of the simulation, including the algorithms for initial and adaptive Bayes estimators, as well as the execution environment. Additionally, I will address the crucial aspect of determining the threshold for jump estimation. Finally, I will conduct a discussion based on numerical result.

We consider Ornstein-Uhlenbeck (OU) process:

$$
dX_t = -\mu X_t dt + \varepsilon \sigma dW_t + \varepsilon dJ_t^\lambda, \quad X_0^{\theta,\varepsilon} = 1.0, \quad (4.1)
$$

where $J\_t^\lambda = \sum\_{k=1}^{N\_t^\lambda} V\_{\tau\_k}$ represents a compound Poisson process with an intensity of $\lambda = 100$. Let $\{V\_{\tau\_k}\}\_{k=1,2,3,\dots}$ be a sequence of random variables with the inverse Gaussian distribution as in Example 3.2.3:

$$
f_\alpha(y) = \begin{cases} \sqrt{\frac{\alpha_2}{2\pi y^3}} \exp \left\{ -\frac{\alpha_2(y-\alpha_1)^2}{2\alpha_1^2 y} \right\} & (y > 0), \\ 0 & (y \leq 0). \end{cases}
$$

Let us denote the jump parameter $\alpha := (\alpha\_1, \alpha\_2)$. The parameter $\theta = (\sigma, \mu, \alpha\_1, \alpha\_2)$ remains unknown, with the true parameter set as $\theta\_0 = (1.0, 2.0, 1.2, 0.5)$. Our parameter space is $\Theta = [0.01, 50.0]^4$. Under combinations of $n = 1000, 2000, 5000$ and $\varepsilon = 0.1, 0.01$, we generated 1000 sample paths $\{X\_{t\_k^n}^{\theta,\varepsilon}\}\_{k=0}^n$ each following Equation (4.1). Subsequently, we calculated the initial Bayes estimator $\hat{\mu}\_{n,\varepsilon}^{(0)}$ and the adaptive Bayes estimator $\hat{\theta}\_{n,\varepsilon,\lambda} = (\hat{\sigma}\_{n,\varepsilon}, \hat{\mu}\_{n,\varepsilon}, \hat{\alpha}\_{1,\lambda}, \hat{\alpha}\_{2,\lambda})$. The means and standard deviations of the initial Bayes estimator $\hat{\mu}\_{n,\varepsilon}^{(0)}$ and the adaptive Bayes estimator $\hat{\theta}\_{n,\varepsilon,\lambda}$ are summarized in Table 1.

We computed the estimator using the MpCN method proposed by Kamatani [6]. The algorithm for the MpCN method is given as follows:

- Choose $\mathbf{z} \in \mathbb{R}^{d\_i}$ for $i = 0, 1, 2, 3$ with $d\_{i\_0} = d\_{i\_2}$.

- Generate $\mathbf{z}\_0 := \rho^{1/2} \mathbf{z} + (1 - \rho)^{1/2} (||x||^2/||w\_1||^2) w\_2$, where $w\_1, w\_2 \sim \mathcal{N}(0, I\_{d\_i})$, ($i = 0, 1, 2, 3$).

- Accept $\mathbf{z}\_0$ as $\mathbf{z}$ with probability $\min\{1, (p\_i(\mathbf{z}\_0)||\mathbf{z}||^2)/(p\_i(\mathbf{z})||\mathbf{z}\_0||^2)\}$ for $i = 0, 1, 2, 3$. Otherwise, discard $\mathbf{z}\_0$.

Here, the target density $p\_i$ is given by

$$
\begin{aligned} \rho_0(\mu) &:= \left( \exp\{\Psi_{n,\varepsilon}^{(0)}(\mu)\} \pi_2(\mu) \right) \cdot \left( \int_{\Theta_2} \exp\{\Psi_{n,\varepsilon}^{(0)}(\mu)\} \pi_2(\mu) d\mu \right)^{-1}, \\ \rho_1(\sigma) &:= \left( \exp\{\Psi_{n,\varepsilon}^{(1)}(\sigma, \hat{\mu}_{n,\varepsilon}^{(0)})\} \pi_1(\sigma) \right) \cdot \left( \int_{\Theta_1} \exp\{\Psi_{n,\varepsilon}^{(1)}(\sigma, \hat{\mu}_{n,\varepsilon})\} \pi_1(\sigma) d\sigma \right)^{-1}, \\ \rho_2(\mu) &:= \left( \exp\{\Psi_{n,\varepsilon}^{(1)}(\hat{\sigma}_{n,\varepsilon}, \mu\} \pi_2(\mu) \right) \cdot \left( \int_{\Theta_2} \exp\{\Psi_{n,\varepsilon}^{(1)}(\hat{\sigma}_{n,\varepsilon}, \mu\}) \pi_2(\mu) d\mu \right)^{-1}, \end{aligned}
$$
