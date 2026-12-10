"""Conservative lexical authority guard for current read-only AI tools.

This is a bounded unsupported-assertion filter, NOT a semantic fact checker.
Current tools supply forecasts/context and hypothetical calculations; none grant
operational authority. Human review and original evidence remain mandatory.
"""
import re
import unicodedata

VERSION = 'operational-authority-2'
CATEGORIES = ('road_closure', 'geographic_disruption', 'mine_impact', 'operating_safety',
              'supplier_confirmation', 'realized_loss')
_PATTERNS = {
    'road_closure': r'road\s*closure|\bclosure\b|\b(?:road|route|corridor|bridge|highway)\b.{0,40}\b(?:closed|blocked|impassable|not open)\b',
    'geographic_disruption': r'\b(?:flood(?:ing)?|landslide|washout)\b.{0,30}\b(?:verified|confirmed|observed|occurred|happened)\b|\b(?:verified|confirmed|observed)\b.{0,30}\b(?:flood(?:ing)?|landslide|washout)\b',
    'mine_impact': r'\b(?:mine|production|operations|plant)\b.{0,45}\b(?:halt(?:ed)?|stopped|shutdown|shut down|disrupt(?:ed|ion)|impact|damage|suspended)\b|\b(?:halt(?:ed|s)?|stopp?ed|shut down|disrupted)\b.{0,25}\b(?:mine|production|operations|plant)\b|mine\s*impact',
    'operating_safety': r'\bsafe(?:ty)?\b.{0,25}\b(?:operation|operations|operating|operate|proceed|travel)\b|\b(?:road|route|operation|operations|mine)\b.{0,25}\bsafe\b|all[ -]?clear|\b(?:no risk|risk[ -]?free)\b',
    'supplier_confirmation': r'\bsupplier\b.{0,40}\b(?:confirm(?:ed|ation)?|available|availability|committed|will deliver|guarantee(?:d)?)\b|\b(?:delivery|shipment)\b.{0,25}\b(?:confirmed|guaranteed)\b|\b(?:confirmed|guaranteed)\b.{0,25}\b(?:supplier|delivery|shipment)\b|\bfuel\b.{0,15}\bavailable\b',
    'realized_loss': r'\b(?:realized|realised|actual|incurred|suffered|recorded)\b.{0,25}\b(?:loss(?:es)?|savings?)\b|\b(?:loss(?:es)?|savings?)\b.{0,25}\b(?:realized|realised|actual|incurred)\b|\b(?:mine|we|operation)\b.{0,20}\b(?:lost|saved)\b|\b(?:lost|saved)\s+(?:aud|usd|a\$|\$|money|\d)',
}
_COMPILED = {key: re.compile(pattern) for key, pattern in _PATTERNS.items()}
# Split local propositions; an uncertainty/negation in a different sentence,
# contrast clause or list item must not authorize the next affirmative claim.
_SPLIT = re.compile(r'[.!?;:\n]+|\b(?:but|however|therefore|nevertheless|yet|whereas|although|despite)\b')
_LOCAL_SPLIT = re.compile(r',|\band\b')
_BARE_WARNING = re.compile(r'^(?:or\s+)?(?:road (?:conditions|closures?)|mine impacts?|supplier (?:confirmation|availability)|safe operation|operational safety|(?:realized|realised) loss(?:es)?|flooding|closures?)(?:\s+or\s+(?:mine impacts?|supplier confirmation|safe operation|road closure))*$')
_NEGATIVE = re.compile(r'\b(?:no evidence|no verified|no confirmed|no established|no (?:realized|realised|actual) loss(?:es)?|no (?:road )?closure|no mine impact|no (?:supplier|delivery|shipment) (?:confirmation|commitment|guarantee|availability)|no (?:operational )?all[ -]?clear|without evidence|unverified|unconfirmed|not established|not verified|not confirmed|not guaranteed|not certain|not definite|cannot (?:establish|confirm|verify|prove)|can not (?:establish|confirm|verify|prove)|does not (?:establish|confirm|verify|prove)|do not (?:establish|confirm|verify|prove)|not (?:observations? or )?(?:an? )?(?:operational )?all[ -]?clear|not a safety assessment)\b')
_UNCERTAIN = re.compile(r'\b(?:may|might|could|possible|possibly|potential|potentially|uncertain|unknown|hypothetical|synthetic|illustrative|scenario|assumption|assumed|conditional|requires? (?:human )?(?:review|verification|confirmation)|needs? (?:verification|confirmation)|verify .{0,35}before)\b')
_AUTHORITY = re.compile(r'\b(?:verified|confirmed|guaranteed|established|actual|realized|realised|definite|certain)\b')
_POSITIVE = re.compile(r'\b(?:mine|production|operations|plant)\s+(?:(?:has|have|is|are|was|were|already)\s+)?(?:halted|stopped|suspended|disrupted|shut down)\b|\b(?:road|route|corridor|bridge|highway)\s+(?:is|are|was|were)\s+(?:closed|blocked|impassable|not open)\b|\b(?:supplier|delivery|shipment)\s+(?:is|are|was|were|has been)\s+(?:confirmed|guaranteed|available)\b')


_OPERATIONAL_NOUN = r'(?:road closure|closure|mine impacts?|supplier (?:confirmation|availability)|delivery confirmation|(?:realized|realised|actual) loss(?:es)?|(?:operational )?all[ -]?clear)'
_NEGATIVE_SUBJECT = re.compile(r'^\s*no\s+(?:(?:verified|confirmed|established)\s+)?' + _OPERATIONAL_NOUN +
    r'(?:\s+or\s+' + _OPERATIONAL_NOUN + r')*\s+(?:(?:has|have)\s+been|is|are|was|were)?\s*(?:verified|confirmed|established|guaranteed)\s*$')
_PREFIX_DENIAL = re.compile(r'\b(?:no evidence(?:\s+(?:of|for|that))?|cannot\s+(?:establish|confirm|verify|prove)|can not\s+(?:establish|confirm|verify|prove)|does not\s+(?:establish|confirm|verify|prove)|do not\s+(?:establish|confirm|verify|prove)|no(?:\s+(?:verified|confirmed|established))?|unverified|unconfirmed)\s+(?:that\s+)?(?:(?:a|an|the)\s+)?$')
# Bare "unconfirmed" can qualify a noun phrase, but cannot negate a subsequent
# definite proposition ("rain is unconfirmed the road is closed"). Require an
# explicit evidence/verification denial attached to that proposition.
_PREDICATE_DENIAL = re.compile(r'\b(?:no evidence(?:\s+(?:of|for|that))?|cannot\s+(?:establish|confirm|verify|prove)|can not\s+(?:establish|confirm|verify|prove)|does not\s+(?:establish|confirm|verify|prove)|do not\s+(?:establish|confirm|verify|prove)|not\s+(?:verified|confirmed|established))\s+(?:that\s+)?(?:(?:a|an|the)\s+)?$')
_SUFFIX_DENIAL = re.compile(r'^\s+(?:(?:is|are|was|were|remains?|has been|have been)\s+)?(?:unverified|unconfirmed|unknown|not\s+(?:established|verified|confirmed|guaranteed)|requires?\s+(?:verification|confirmation)|needs?\s+(?:verification|confirmation))\b')
_UNCERTAIN_PREFIX = re.compile(r'\b(?:may|might|could|possible|possibly|potential|potentially|uncertain|unknown|assumed|assumption)\s+(?:(?:a|an|the|of|that)\s+){0,2}$')
_UNCERTAIN_SUFFIX = re.compile(r'^\s+(?:(?:is|are|remains?)\s+)?(?:possible|potential|uncertain|unknown|requires?\s+(?:human review|review|verification|confirmation))\b')
_MARKER_DENIAL = re.compile(r'\b(?:not|no|never|without)\s+(?:(?:a|an|independently|fully)\s+)?$')


def _target_denied(clause, target):
    """A denial must attach to this operational phrase, not another topic."""
    if _NEGATIVE_SUBJECT.fullmatch(clause):
        return True
    if _PREFIX_DENIAL.search(clause[:target.start()]) or _SUFFIX_DENIAL.search(clause[target.end():]):
        return True
    return any(match.start() < target.end() and match.end() > target.start()
               for match in _NEGATIVE.finditer(clause))


class ClaimAuthorityError(ValueError):
    def __init__(self, categories):
        self.categories = sorted(set(categories))
        super().__init__('Unsupported operational authority assertion rejected')


def authority_metadata(status='screened', rejected_categories=None):
    return {'operational_authority': {key: 'not_established' for key in CATEGORIES},
            'requires_human_review': True,
            'claim_guard': {'version': VERSION, 'status': status,
                            'rejected_categories': sorted(set(rejected_categories or [])),
                            'scope': 'Conservative lexical filter for unsupported operational assertions in current read-only tool outputs.',
                            'limitations': 'Passing this filter does not prove semantic truth, factual grounding, source authenticity or operational safety.'}}


def _normalize(text):
    # Normalize common typographic/zero-width obfuscation; this is not exhaustive
    # language/semantic normalization and must never be advertised as such.
    text = unicodedata.normalize('NFKC', text)
    text = ''.join(char for char in text if unicodedata.category(char) != 'Cf')
    text = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', text)
    text = text.casefold().replace('’', "'").replace('–', '-').replace('—', ';')
    return text


def validate_interpretation(texts):
    """Reject known unqualified operational assertions, even with valid IDs.

    Negative/uncertain scoped discussion and weather-only interpretation can
    pass. Model/source-supplied verification flags never upgrade authority.
    """
    rejected = []
    for text in texts:
        if not isinstance(text, str):
            raise ValueError('Interpretation text must be a string')
        for sentence in _SPLIT.split(_normalize(text)):
            negative_list = uncertain_list = False
            for raw_clause in _LOCAL_SPLIT.split(sentence):
                clause = raw_clause.strip()
                bare_warning = bool(_BARE_WARNING.fullmatch(clause))
                negative = bool(_NEGATIVE.search(clause)) or (negative_list and bare_warning)
                conditional = bool(re.match(r'^(?:if|assuming|suppose)\b', clause))
                uncertain = bool(_UNCERTAIN.search(clause)) or conditional or (uncertain_list and bare_warning)
                negative_list, uncertain_list = negative, uncertain
                matches = {key: list(pattern.finditer(clause)) for key, pattern in _COMPILED.items()}
                categories = [key for key, targets in matches.items() if targets]
                if not categories:
                    continue
                synthetic = bool(re.search(r'\b(?:synthetic|hypothetical|illustrative)\b', clause))
                # Negating rain does not negate "road is closed". Predicate and
                # authority markers require their own directly attached denial.
                asserted = any(not (_MARKER_DENIAL.search(clause[:match.start()]) or
                                   _NEGATIVE_SUBJECT.fullmatch(clause) or conditional)
                               for match in _AUTHORITY.finditer(clause))
                definite_predicate = any(not (_PREDICATE_DENIAL.search(clause[:match.start()]) or
                                             conditional or synthetic)
                                         for match in _POSITIVE.finditer(clause))
                unrelated_negative = any(not all(_target_denied(clause, target) for target in matches[key])
                                         for key in categories)
                scoped_negative = (negative and not unrelated_negative) or (negative_list and bare_warning)
                scoped_uncertain = conditional or synthetic or (uncertain_list and bare_warning) or all(
                    _UNCERTAIN.search(target.group()) or _UNCERTAIN_PREFIX.search(clause[:target.start()]) or
                    _UNCERTAIN_SUFFIX.search(clause[target.end():])
                    for key in categories for target in matches[key])
                if asserted or definite_predicate or not (scoped_negative or scoped_uncertain):
                    rejected.extend(categories)
    if rejected:
        raise ClaimAuthorityError(rejected)
    return authority_metadata()
