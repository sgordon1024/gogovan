"""Render the awning state that this installation can actually verify."""


def awning_html(can_control=False):
    return """<section class="control-card awning-group" aria-labelledby="awning-heading">
<h2 id="awning-heading">Awning</h2>
<p class="detail">App control unavailable. Use the coach’s awning switch.</p>
<details><summary>Why are Extend and Retract unavailable?</summary>
<dl class="awning-status">
<div><dt>Transmission</dt><dd>Park unverified</dd></div>
<div><dt>Motor stopped</dt><dd>No feedback</dd></div>
</dl>
</details></section>"""
