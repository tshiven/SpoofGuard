"""GPS L1 C/A code generator for PRN 1-32 (IS-GPS-200)."""

# PRN -> the two G2 stages that are XORed together (stages numbered 1-10)
TAPS = dict(enumerate([
    (2,6),(3,7),(4,8),(5,9),(1,9),(2,10),(1,8),(2,9),
    (3,10),(2,3),(3,4),(5,6),(6,7),(7,8),(8,9),(9,10),
    (1,4),(2,5),(3,6),(4,7),(5,8),(6,9),(1,3),(4,6),
    (5,7),(6,8),(7,9),(8,10),(1,6),(2,7),(3,8),(4,9)], start=1))

def ca_code(prn):
    """Return one period of the C/A code: a list of 1023 chips, each 0 or 1."""
    g1 = [1] * 10          # stage 1 is index 0, list of ones for g1 and g2
    g2 = [1] * 10          # stage 10 is index 9
    a, b = TAPS[prn]       #two tap positions
    chips = []
    for _ in range(1023):
        g2_out = g2[a - 1] ^ g2[b - 1]
        chip = g2_out ^ g1[9]
        chips.append(chip)
        # G1 feedback: stages 3, 10
        g1_feedback = g1[2] ^ g1[9]
        # G2 feedback: stages 2, 3, 6, 8, 9, 10
        g2_feedback = g2[1] ^ g2[2] ^ g2[5] ^ g2[7] ^ g2[8] ^ g2[9]
        # shift both, putting the feedback at the front
        for i in range(9, 0, -1):
            g1[i] = g1[i - 1]
            g2[i] = g2[i - 1]
        g1[0] = g1_feedback
        g2[0] = g2_feedback
    return chips


if __name__ == "__main__":
    for prn in TAPS:
        first10 = "".join(map(str, ca_code(prn)[:10]))
        print(f"PRN {prn:2d}: {int(first10, 2):04o}")
