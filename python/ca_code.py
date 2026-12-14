"""GPS L1 C/A code generator for PRN 1-32 (IS-GPS-200)."""

#Given a PRN number(1-32), this program generates the corresponding C/A code sequence of 1023 chips (0 or 1) that will be used to 
#identify and track satellite signal through correlation.

#For this, we use two 10 bit LFSRs which are 20 flip flops. Intialize both to ones.

#During each iteration, we compute the output of the G2 register by XORing the two tap positions for the given PRN number. 
#Then we XOR the G2 output with the last bit of G1 to get the next chip of the C/A code.

#Feedback bits calcaulated using XORs of specific stages. It is shifted to front and rest are shifted to right.

#PRN changes output but not feedback. This repeats 1023 to generate complete period of satellite C/A code. 

TAPS = dict(enumerate([
    (2,6),(3,7),(4,8),(5,9),(1,9),(2,10),(1,8),(2,9),
    (3,10),(2,3),(3,4),(5,6),(6,7),(7,8),(8,9),(9,10),
    (1,4),(2,5),(3,6),(4,7),(5,8),(6,9),(1,3),(4,6),
    (5,7),(6,8),(7,9),(8,10),(1,6),(2,7),(3,8),(4,9)], start=1))

def ca_code(prn):
    """Return one period of the C/A code: a list of 1023 chips, each 0 or 1."""
    g1 = [1] * 10          # Intializing the 20 flip flops to 1.
    g2 = [1] * 10         
    a, b = TAPS[prn]       #Two tap positions based on PRN
    chips = []
    for _ in range(1023):             #For complete period of C/A code
        g2_out = g2[a - 1] ^ g2[b - 1] #output XORing tap positions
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
        #Taking first 10 chips of C/A code & converting to octal
        first10 = "".join(map(str, ca_code(prn)[:10]))
        print(f"PRN {prn:2d}: {int(first10, 2):04o}")
