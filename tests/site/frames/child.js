/* Same-origin child frame — #child-btn -> EV|child-btn|ok in #child-log. */
document.getElementById("child-btn").addEventListener("click", function () {
  var li = document.createElement("li");
  li.textContent = "EV|child-btn|ok";
  document.getElementById("child-log").appendChild(li);
});
