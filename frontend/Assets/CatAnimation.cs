
using UnityEngine;
using System.Collections;

public class CatAnimation : MonoBehaviour
{
    private Animator animator;

    private bool isSleeping = false;
    private bool isBusy = false;

    private string[] randomActions =
    {
        "Lay",
        "Licking",
        "Sitting",
        "Sleep"
    };

    void Start()
    {
        animator = GetComponent<Animator>();

        if (animator == null)
        {
            Debug.LogError("Animator not found!");
            return;
        }

        StartCoroutine(AutoWalk());
        StartCoroutine(RandomIdleActions());
    }

    // Random walking
    IEnumerator AutoWalk()
    {
        while (true)
        {
            yield return new WaitForSeconds(
                Random.Range(30f, 40f)
            );

            if (!isSleeping && !isBusy)
            {
                isBusy = true;

                animator.SetBool("IsWalking", true);

                yield return new WaitForSeconds(
                    Random.Range(2f, 4f)
                );

                animator.SetBool("IsWalking", false);

                isBusy = false;
            }
        }
    }

    // Random idle animations
    IEnumerator RandomIdleActions()
    {
        while (true)
        {
            yield return new WaitForSeconds(
                Random.Range(30f, 40f)
            );

            if (!isSleeping && !isBusy)
            {
                isBusy = true;

                string action = randomActions[
                    Random.Range(0, randomActions.Length)
                ];

                animator.SetTrigger(action);

                if (action == "Sleep")
                {
                    isSleeping = true;

                    yield return new WaitForSeconds(12f);

                    animator.SetTrigger("Wake Up");

                    yield return new WaitForSeconds(1f);

                    isSleeping = false;
                }
                else
                {
                    yield return new WaitForSeconds(
                        Random.Range(4f, 6f)
                    );
                }

                isBusy = false;
            }
        }
    }

    // Eat button
    public void Eat()
    {
        if (isSleeping || isBusy) return;

        StartCoroutine(PlayAction("Eat"));
    }

    // Sleep button
    public void Sleep()
    {
        if (isSleeping || isBusy) return;

        isSleeping = true;
        animator.SetTrigger("Sleep");
    }

    // Wake up button
    public void WakeUp()
    {
        if (!isSleeping) return;

        isSleeping = false;
        animator.SetTrigger("Wake Up");
    }

    // Play button
    public void Play()
    {
        if (isSleeping || isBusy) return;

        StartCoroutine(PlayAction("Play"));
    }

    // Other actions
    IEnumerator PlayAction(string trigger)
    {
        isBusy = true;

        animator.SetTrigger(trigger);

        yield return new WaitForSeconds(3f);

        isBusy = false;
    }
}
