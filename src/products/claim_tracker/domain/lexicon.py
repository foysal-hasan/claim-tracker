"""Word lists for finding and matching claims. English only."""

SYNONYMS = [  # All words in a row count as the same word when claims are matched.
    ["unemployment", "jobless", "joblessness"], ["crime", "crimes", "offences", "offenses"],
    ["tax", "taxes", "taxation"], ["doubled", "twofold"],
    ["fell", "dropped", "declined", "decreased", "down", "fallen", "drop"],
    ["rose", "increased", "climbed", "up", "risen", "grew", "jumped"],
    ["pupils", "students", "schoolchildren"], ["road", "street", "highway"], ["doctors", "physicians", "gps"],
    ["vaccine", "vaccines", "jab", "jabs", "shot", "shots"], ["money", "cash", "funds"],
    ["homes", "houses", "housing"], ["cars", "vehicles", "automobiles"], ["mayor", "mayoral"],
]
UPWARD = ["rose", "rise", "rising", "grow", "doubled", "tripled", "raised"]
DOWNWARD = ["fell", "fall", "halved", "reduced", "cut", "lowered"]
OPPOSITES = [  # Two claims with words from different sides are not the same claim.
    (["highest", "most", "biggest", "largest", "maximum"], ["lowest", "least", "fewest", "smallest", "minimum"]),
    (["higher", "more", "greater", "bigger", "larger"], ["lower", "less", "fewer", "smaller"]),
    (["best", "better"], ["worst", "worse"]),
    (["opened", "built"], ["closed", "demolished"]), (["banned"], ["allowed", "legalised"]),
]
OPINION = [
    "i think", "i believe", "we believe", "i feel", "in my opinion", "should", "must", "deserve", "deserves",
    "beautiful", "wonderful", "terrible", "hope", "proud",
]
FUTURE = ["will", "going to", "plans to", "promise", "promises", "pledge", "pledges", "by next year", "would"]
COMPARISON = [
    "more than", "less than", "fewer", "higher", "lower", "highest", "lowest", "most", "least", "biggest", "largest",
    "worst", "best", "record", "first", "only", "doubled", "tripled", "halved", "twice", "never", "every", "no other",
]
CAUSE = [
    "caused", "causes", "because of", "due to", "led to", "leads to", "thanks to", "results in", "reduce", "reduces",
    "reduced", "prevents", "increases", "made",
]
CHANGE = [
    "rose", "fell", "dropped", "increased", "decreased", "cut", "grew", "declined", "climbed", "jumped", "spent",
    "built", "closed", "banned", "voted",
]
