"""Awning panel for the coach controls page."""


def awning_html(can_control=False):
    """The owner session alone cannot establish Park or confirm a motor stop."""
    # The restored vehicle feed supplies no gear or awning feedback. The
    # original CAN bridge starts latched motion, so neither direction is
    # exposed as a form or request until the interlock and stop are verified.
    return """<section class="control-card awning-group" aria-labelledby="awning-heading">
<h2 id="awning-heading">Awning</h2>
<dl class="awning-status">
<div><dt>Gear</dt><dd>Park unverified</dd></div>
<div><dt>Awning position</dt><dd>Unknown</dd></div>
</dl>
<p class="detail" id="awning-note">Use the coach’s awning control until the app can verify Park and stop the motor.</p>
<div class="awning-actions" role="group" aria-label="Awning controls" aria-describedby="awning-note">
<button type="button" disabled>Extend</button>
<button type="button" disabled>Retract</button>
</div></section>"""
