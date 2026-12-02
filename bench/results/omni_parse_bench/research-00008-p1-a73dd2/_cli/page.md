# page.png

This article has been accepted for publication in a future issue of this journal, but has not been fully edited. Content may change prior to final publication. Citation information: DOI 10.1109/TIP.2022.3164543, IEEE Transactions on Image Processing

6

not only makes the IDs Present in the current batch Updated (PU) but also makes the IDs Absent in the current batch Updated (AU). And the effects of structure-aligned strategy on the feature space are shown in Fig. 5. It maintains the relative structural position of all IDs during training, making the memory elements effectively in representing global prior information. And this strategy can be formulated as follows:

$$
\mathcal{M}[i]^t = \begin{cases} \frac{(1-\alpha)}{|\mathcal{B}|} \sum_{b \in \mathcal{B}, y_b = i} F(b) + \alpha \mathcal{M}[i]^{t-1} & \text{if } i \in y_{\mathcal{B}} \\ (1-\beta) \left( \frac{1}{|\mathcal{B}|} \sum_{b \in \mathcal{B}} F(b) - \mathcal{M}[i]^{t-1} \right) + \beta \mathcal{M}[i]^{t-1} & \text{otherwise.} \end{cases} \quad (9)
$$

Eq. (9) shows the memory update strategy for the ID $i$. And the label set $y\_{\mathcal{B}}$ is composed of the IDs present in the current batch $\mathcal{B}$ under the iteration $t$. $|\mathcal{B}|$ is the batch size. For the IDs present in the current batch, the corresponding elements in GSAM are updated under the momentum update strategy with the parameter $\alpha$. Meanwhile, for the IDs absent in the current batch, the corresponding elements are updated towards the alignment direction of averaged movement of the IDs in the current batch with momentum $\beta$.

3. *The Supervision under GSAM:* In this part, we show how to utilize GSAM during training. GSAM can be used as global prior information to supervise the training process through a typical Cross-Entropy loss. Besides, to further ensure the compactness in the feature space, GSAM can also be used to constrain the intra-class variance. The loss function that corresponds to GSAM is defined as:

$$
\mathcal{L}_{GSAM} = \mathcal{L}_{CE}(F(X)\mathcal{M}^T/\tau, Y) + (F(X) - \overline{F(X)})^2, \quad (10)
$$

where the operation between $F(x)$ and $\mathcal{M}$ is matrix multiplication. $\tau$ denotes the temperature to balance the feature distribution, and $F(x)$ denotes the averaged feature along batch dimension.

To emphasize, in the training phase, the parameter and computation cost introduced by GSAM increases linearly with the number of IDs. In the inference phase, GSAM is not involved, thus it does not introduce any extra cost.

#### D. The Whole Training Process

Since the feature extractor is not reliable at the early training stages, the memory elements at the early stages may be unstable to represent the global prior information. Therefore, the weight for $\mathcal{L}\_{GSAM}$ should be smaller at the early training stages to stabilize the training process, which requires that the fusion factor $\gamma\_t$ should be monotonically increasing with the increase of training iterations. The total loss function of our method is formulated as:

$$
\mathcal{L}_{total} = \mathcal{L}_{DRPL} + \gamma_t \mathcal{L}_{GSAM}, \quad (11)
$$

where $\gamma\_t = \sin\left(\frac{\pi t}{2T}\right)$ is a fusion factor and it focuses on smoothing the training process. $t$ is the current iteration and $T$ is the total iterations. And the optimization process of GaitMPL is summarized in Alg. 1.

#### Algorithm 1: Training Process of GaitMPL

**Input:** Training data $X = \{x\_1, x\_2, \dots, x\_N\}$, ID set $\mathcal{I}$, feature extractor $F$, memory bank $\mathcal{M}$, max iteration number $T$.

**Output:** Trained feature extractor $F$.

```
1 for $i$ in $\mathcal{I}$ do
2    // Initialize memory bank
3    $\mathcal{M}[i] \leftarrow \frac{1}{N_s} \sum_{b \in X, y_b = i} F(b) ;$
4 for $iter = 1, \dots, T$ do
5    // Calculate the features $f = (f_i)|_{\mathcal{B}}$ of samples in current batch $\mathcal{B}$
6    $f_i \leftarrow F(x_i)$ s.t. $x_i \in \mathcal{B} ;$
7    Update $\mathcal{M}$ based on Eq. (9);
8    // Calculate the distance matrix $D = (D_{ij})|_{\mathcal{B} \times |\mathcal{B}|}$
9    $D_{ij} \leftarrow d(f_i, f_j) ;$
10  Reweight $D$ into $D'$ based on Eq. (4);
11 Compute the $\mathcal{L}_{DRPL}$ with $D'$ based on Eq. (7);
12 Compute the $\mathcal{L}_{GSAM}$ with $\mathcal{M}$ based on Eq. (10);
13 Compute the $\mathcal{L}_{Total}$ based on Eq. (11);
14 Backpropagation and update feature extractor $F$;
15 Return $F$;
```

#### IV. EXPERIMENTS

##### A. Datasets and Evaluation Protocols

1. *CASIA-B [8]:* This dataset is the most commonly used dataset, which is composed of 124 IDs. Each ID contains 11 viewpoints uniformly distributed in [0^\circ, 180^\circ], and each viewpoint contains 10 sequences, i.e., 6 NM (Normal), 2 BG (with Bag), and 2 CL (Clothing). Thus, this dataset contains 124 \times 11 \times (6+2+2) = 13640 sequences. For dataset partition, there are several mainstream protocols [65]. For justification, our experiments use the popular protocol proposed by [66]. We take the first 74 IDs for training and the rest 50 IDs for testing. For evaluation, in each ID, the first 4 sequences of NM condition (NM #1-4) are regarded as the gallery, and the remaining 6 sequences are regarded as the probe.

2. *OU-MVLP [9]:* This dataset is the largest public gait dataset, which is composed of 10307 IDs (5153 IDs for training and 5154 IDs for testing). Besides, all instances are regarded as NM. Each ID has 14 viewpoints, which are more diverse than the viewpoints in CASIA-B, and they are uniformly distributed between [0^\circ, 90^\circ] and [180^\circ, 270^\circ] at an interval of 15^\circ. For evaluation, the first sequence of each ID is treated as the gallery while the rest is the probe.

##### B. Implementation Details

We adopt MT3D [36] and GaitGL [67] as the feature extractor of GaitMPL(M) and GaitMPL(G) respectively. Since DRPL and GSAM are model-agnostic to be applied to any method, thus all network configuration of GaitMPL is the same as the selected feature extractor, such as architecture, feature dimension, resolution, optimizer, and batch size.

We adopt the same hyperparameters on all methods and datasets. In DRPL, $\delta\_{min}$ is set to 0.1 and $\epsilon$ is set to 1.4. The

1057-7149 (c) 2021 IEEE. Personal use is permitted, but republication/redistribution requires IEEE permission. See http://www.ieee.org/publications\_standards/publications/rights/index.html for more information. Authorized licensed use limited to: SHANGHAI UNIVERSITY. Downloaded on June 28, 2022 at 11:31:32 UTC from IEEE Xplore. Restrictions apply.
